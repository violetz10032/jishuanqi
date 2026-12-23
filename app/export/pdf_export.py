"""PDF 导出：执行款分配方案。

使用 ReportLab 内置的 Adobe CJK 字体（STSong-Light），
不依赖系统安装中文字体，因此在没有中文环境的 Windows 上也能正常显示。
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
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from ..core.money import D, fmt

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
        "title": ParagraphStyle(
            "title", fontName=FONT_NAME, fontSize=20, leading=30, alignment=TA_CENTER, spaceAfter=6
        ),
        "subtitle": ParagraphStyle(
            "subtitle", fontName=FONT_NAME, fontSize=10.5, leading=16, alignment=TA_CENTER,
            textColor=colors.HexColor("#52525B"), spaceAfter=14,
        ),
        "heading": ParagraphStyle(
            "heading", fontName=FONT_NAME, fontSize=12.5, leading=20, spaceBefore=10, spaceAfter=6
        ),
        "body": ParagraphStyle(
            "body", fontName=FONT_NAME, fontSize=10.5, leading=19, alignment=TA_JUSTIFY,
            firstLineIndent=21, spaceAfter=4,
        ),
        "plain": ParagraphStyle(
            "plain", fontName=FONT_NAME, fontSize=10.5, leading=19, alignment=TA_JUSTIFY, spaceAfter=4
        ),
        "note": ParagraphStyle(
            "note", fontName=FONT_NAME, fontSize=9, leading=15, textColor=colors.HexColor("#52525B"),
            alignment=TA_RIGHT,
        ),
        "cell": ParagraphStyle("cell", fontName=FONT_NAME, fontSize=8.5, leading=12),
        "cellr": ParagraphStyle("cellr", fontName=FONT_NAME, fontSize=8.5, leading=12, alignment=TA_RIGHT),
        "cellh": ParagraphStyle("cellh", fontName=FONT_NAME, fontSize=8.5, leading=12, alignment=TA_CENTER),
    }


def _p(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(str(text)), style)


def _table(data: list[list[str]], widths: list[float], styles: dict) -> Table:
    formatted = [[_p(cell, styles["cellh"]) for cell in data[0]]]
    for row in data[1:]:
        formatted.append([_p(row[0], styles["cell"])] + [_p(c, styles["cellr"]) for c in row[1:]])
    table = Table(formatted, colWidths=widths, repeatRows=1, hAlign="CENTER")
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#C9C9D4")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDEDF5")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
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


def export_pdf(snapshot: dict[str, Any], path: str | Path, debtor: str = "") -> Path:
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
        title="执行款分配方案",
        author="执行款核算与分配工具",
    )
    story = []
    results = snapshot.get("results", [])
    dist = snapshot.get("distribution")

    story.append(_p("执行款分配方案", styles["title"]))
    story.append(_p(f"（核算截止日：{snapshot.get('cutoff', '')}）", styles["subtitle"]))

    story.append(_p("一、基本情况", styles["heading"]))
    case_nos = "、".join(sorted({r["case_no"] for r in results})) or "（未填写）"
    story.append(_p(f"申请执行人：{'、'.join(r['creditor'] for r in results) or '（未填写）'}", styles["body"]))
    story.append(_p(f"被执行人：{debtor or '（未填写）'}", styles["body"]))
    story.append(_p(f"执行案号：{case_nos}", styles["body"]))
    if dist:
        req = dist.get("request", {})
        story.append(
            _p(
                f"本次到位款项 {fmt(req.get('amount', '0'))} 元，扣除执行费用 "
                f"{fmt(req.get('execution_fee', '0'))} 元后，可分配金额 {fmt(dist.get('distributable', '0'))} 元。",
                styles["body"],
            )
        )

    story.append(_p("二、债权核算结果", styles["heading"]))
    data = [["执行案号", "债权人", "判决本金", "费用", "一般利息", "加倍利息", "已清偿", "剩余债权"]]
    for r in results:
        data.append([
            r["case_no"], r["creditor"], fmt(r["principal_in"]), fmt(r["court_costs_in"]),
            fmt(r["general_interest"]), fmt(r["double_interest"]), fmt(r["total_paid"]),
            fmt(r["total_outstanding"]),
        ])
    data.append([
        "合计", "", fmt(sum((D(r["principal_in"]) for r in results), D("0"))),
        fmt(sum((D(r["court_costs_in"]) for r in results), D("0"))),
        fmt(sum((D(r["general_interest"]) for r in results), D("0"))),
        fmt(sum((D(r["double_interest"]) for r in results), D("0"))),
        fmt(sum((D(r["total_paid"]) for r in results), D("0"))),
        fmt(sum((D(r["total_outstanding"]) for r in results), D("0"))),
    ])
    story.append(
        _table(
            data,
            [2.8 * cm, 2.0 * cm, 2.4 * cm, 1.5 * cm, 2.1 * cm, 2.0 * cm, 1.8 * cm, 2.0 * cm],
            styles,
        )
    )
    story.append(Spacer(1, 6))

    if dist:
        story.append(KeepTogether([_p("三、分配方案", styles["heading"])]))
        req = dist.get("request", {})
        story.append(
            _p(
                f"分配方式：{req.get('mode_label', '')}；优先债权先行："
                f"{'是' if req.get('settle_priority_first') else '否'}；尾差处理："
                f"{req.get('tie_break_label', req.get('tie_break', ''))}。",
                styles["body"],
            )
        )
        data = [["执行案号", "债权人", "顺位", "优先债权", "普通债权", "本次分配", "分配后剩余"]]
        for line in dist.get("lines", []):
            data.append([
                line["case_no"], line["creditor"], str(line["priority_rank"]),
                fmt(line["priority_amount"]), fmt(line["ordinary_amount"]),
                fmt(line["total"]), fmt(line["remaining_after"]),
            ])
        data.append(["合计", "", "", "", "", fmt(dist.get("allocated_total", "0")), ""])
        story.append(_table(data, [3.2 * cm, 2.6 * cm, 1.2 * cm, 2.6 * cm, 2.6 * cm, 2.6 * cm, 2.6 * cm], styles))
        story.append(Spacer(1, 4))
        story.append(
            _p(
                f"本次分配合计 {fmt(dist.get('allocated_total', '0'))} 元，"
                f"未分配余额 {fmt(dist.get('unallocated', '0'))} 元。",
                styles["body"],
            )
        )
        story.append(_p("四、分配过程说明", styles["heading"]))
        for line in dist.get("trace", []):
            story.append(_p(line, styles["body"]))

    story.append(_p("五、法律依据与规则适用", styles["heading"]))
    applicable = [ev for ev in snapshot.get("rule_evaluations", []) if ev.get("status") == "applicable"]
    for ev in applicable:
        basis = "；".join(f"{b['source']}{b['article']}" for b in ev.get("legal_basis", []))
        story.append(_p(f"{ev['rule_id']} {ev['title']}（规则版本 {ev['rule_version']}）：{basis}", styles["body"]))
    if not applicable:
        story.append(_p("本次未命中任何自动提示规则，请人工核对适用法律。", styles["body"]))

    review = snapshot.get("review")
    if review:
        story.append(_p("六、复核情况", styles["heading"]))
        story.append(_p(f"复核结论：{review.get('summary', '')}。", styles["body"]))
        for item in review.get("items", []):
            if item.get("level") in ("error", "warning"):
                story.append(_p(f"[{item.get('level_label')}] {item.get('title')}：{item.get('detail')}", styles["body"]))

    story.append(_p("七、说明事项", styles["heading"]))
    for note in [
        "1. 本方案由执行款核算与分配工具生成，所有金额均按核算截止日计算，采用实际天数、年利率除以 365 的口径，逐段四舍五入至分。",
        "2. 加倍部分债务利息按日万分之一点七五计算，基数为尚未清偿的、生效法律文书确定的除一般债务利息之外的金钱债务。",
        "3. 本方案所载法律规则仅为提示，是否适用及最终分配结果由承办人审查确认。",
        f"4. 本方案对应核算快照 {snapshot.get('snapshot_id', '')}，规则版本 {snapshot.get('rules_version', '')}，"
        f"引擎版本 {snapshot.get('engine_version', '')}。",
    ]:
        story.append(_p(note, styles["body"]))

    story.append(Spacer(1, 16))
    story.append(_p(f"生成时间：{snapshot.get('created_at', '')}", styles["note"]))
    story.append(_p(f"快照指纹：{snapshot.get('payload_hash', '')}", styles["note"]))

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return out
