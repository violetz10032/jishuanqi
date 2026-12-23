"""Word 导出：执行款分配方案。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.money import D, fmt

# python-docx 依赖 lxml；安卓打包时可能不可用，因此改为可选导入，
# 由调用方决定是否降级到 app/export/docx_lite.py。
try:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt

    DOCX_AVAILABLE = True
except ImportError:  # pragma: no cover
    Document = None  # type: ignore
    WD_TABLE_ALIGNMENT = WD_ALIGN_PARAGRAPH = None  # type: ignore
    qn = None  # type: ignore
    Cm = Pt = None  # type: ignore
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
    run = p.add_run(text)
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
            _set_font(p.add_run(str(value)), BODY_FONT, 9, False)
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


def export_word(snapshot: dict[str, Any], path: str | Path, court: str = "", debtor: str = "") -> Path:
    if not DOCX_AVAILABLE:
        raise ImportError("当前环境缺少 python-docx，无法生成 Word；请改用 docx_lite")
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = BODY_FONT
    normal.font.size = Pt(12)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)

    _para(doc, "执行款分配方案", size=22, bold=True, font=TITLE_FONT,
          align=WD_ALIGN_PARAGRAPH.CENTER, space_after=4)
    subtitle = f"（核算截止日：{snapshot.get('cutoff', '')}）"
    _para(doc, subtitle, size=12, align=WD_ALIGN_PARAGRAPH.CENTER, space_after=14)

    results = snapshot.get("results", [])
    dist = snapshot.get("distribution")

    # 一、基本情况
    _heading(doc, "一、基本情况")
    case_nos = "、".join(sorted({r["case_no"] for r in results})) or "（未填写）"
    _para(doc, f"申请执行人：{'、'.join(r['creditor'] for r in results) or '（未填写）'}", indent=True)
    _para(doc, f"被执行人：{debtor or '（未填写）'}", indent=True)
    _para(doc, f"执行案号：{case_nos}", indent=True)
    if dist:
        req = dist.get("request", {})
        _para(
            doc,
            f"本次到位款项 {_money(req.get('amount', '0'))} 元，扣除执行费用 "
            f"{_money(req.get('execution_fee', '0'))} 元后，可分配金额 "
            f"{_money(dist.get('distributable', '0'))} 元。",
            indent=True,
        )
    else:
        _para(doc, "本次仅完成债权核算，尚未生成分配结果。", indent=True)

    # 二、债权核算
    _heading(doc, "二、债权核算结果")
    _para(doc, "各债权人截至核算截止日的债权构成如下（单位：元）：", indent=True)
    rows = []
    for r in results:
        rows.append([
            r["case_no"],
            r["creditor"],
            _money(r["principal_in"]),
            _money(r["court_costs_in"]),
            _money(r["general_interest"]),
            _money(r["double_interest"]),
            _money(r["total_paid"]),
            _money(r["total_outstanding"]),
        ])
    rows.append([
        "合计", "",
        _money(sum((D(r["principal_in"]) for r in results), D("0"))),
        _money(sum((D(r["court_costs_in"]) for r in results), D("0"))),
        _money(sum((D(r["general_interest"]) for r in results), D("0"))),
        _money(sum((D(r["double_interest"]) for r in results), D("0"))),
        _money(sum((D(r["total_paid"]) for r in results), D("0"))),
        _money(sum((D(r["total_outstanding"]) for r in results), D("0"))),
    ])
    _table(
        doc,
        ["执行案号", "债权人", "判决本金", "费用", "一般利息", "加倍利息", "已清偿", "剩余债权"],
        rows,
        widths=[2.6, 2.0, 2.0, 1.6, 1.8, 1.8, 1.8, 2.2],
    )

    # 三、分配方案
    if dist:
        _heading(doc, "三、分配方案")
        _para(
            doc,
            f"分配方式：{dist.get('request', {}).get('mode_label', '')}；"
            f"优先债权先行：{'是' if dist.get('request', {}).get('settle_priority_first') else '否'}；"
            f"尾差处理：{dist.get('request', {}).get('tie_break_label', '')}。",
            indent=True,
        )
        rows = []
        for line in dist.get("lines", []):
            rows.append([
                line["case_no"],
                line["creditor"],
                str(line["priority_rank"]),
                _money(line["priority_amount"]),
                _money(line["ordinary_amount"]),
                _money(line["total"]),
                _money(line["remaining_after"]),
            ])
        rows.append(["合计", "", "", "", "", _money(dist.get("allocated_total", "0")), ""])
        _table(
            doc,
            ["执行案号", "债权人", "顺位", "优先债权", "普通债权", "本次分配", "分配后剩余"],
            rows,
            widths=[2.6, 2.2, 1.2, 2.2, 2.2, 2.2, 2.4],
        )
        _para(
            doc,
            f"本次分配合计 {_money(dist.get('allocated_total', '0'))} 元，"
            f"未分配余额 {_money(dist.get('unallocated', '0'))} 元。",
            indent=True,
        )
        # 四、分配过程
        _heading(doc, "四、分配过程说明")
        for line in dist.get("trace", []):
            _para(doc, line, size=11, indent=True)

    # 五、法律依据
    _heading(doc, "五、法律依据与规则适用")
    for ev in snapshot.get("rule_evaluations", []):
        if ev.get("status") != "applicable":
            continue
        basis = "；".join(f"{b['source']}{b['article']}" for b in ev.get("legal_basis", []))
        _para(doc, f"{ev['rule_id']} {ev['title']}（规则版本 {ev['rule_version']}）：{basis}",
              size=11, indent=True, space_after=3)
    if not any(ev.get("status") == "applicable" for ev in snapshot.get("rule_evaluations", [])):
        _para(doc, "本次未命中任何自动提示规则，请人工核对适用法律。", size=11, indent=True)

    # 六、复核
    review = snapshot.get("review")
    if review:
        _heading(doc, "六、复核情况")
        _para(doc, f"复核结论：{review.get('summary', '')}。", indent=True)
        for item in review.get("items", []):
            if item.get("level") in ("error", "warning"):
                _para(doc, f"[{item.get('level_label')}] {item.get('title')}：{item.get('detail')}",
                      size=11, indent=True, space_after=3)

    # 七、说明
    _heading(doc, "七、说明事项")
    _para(doc,
          "1. 本方案由执行款核算与分配工具生成，所有金额均按核算截止日计算，"
          "计息采用实际天数、年利率除以 365 的口径，逐段四舍五入至分。",
          size=11, indent=True)
    _para(doc,
          "2. 加倍部分债务利息按日万分之一点七五计算，基数为尚未清偿的、"
          "生效法律文书确定的除一般债务利息之外的金钱债务。",
          size=11, indent=True)
    _para(doc,
          "3. 本方案所载法律规则仅为提示，是否适用及最终分配结果由承办人审查确认。",
          size=11, indent=True)
    _para(doc,
          f"4. 本方案对应核算快照 {snapshot.get('snapshot_id', '')}，"
          f"规则版本 {snapshot.get('rules_version', '')}，引擎版本 {snapshot.get('engine_version', '')}。",
          size=11, indent=True)

    _para(doc, "")
    _para(doc, f"生成时间：{snapshot.get('created_at', '')}", size=11, align=WD_ALIGN_PARAGRAPH.RIGHT)
    _para(doc, f"快照指纹：{snapshot.get('payload_hash', '')}", size=9, align=WD_ALIGN_PARAGRAPH.RIGHT)

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return out
