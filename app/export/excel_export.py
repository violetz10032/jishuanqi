"""Excel 导出：债权核算及分配明细。

所有数据均来自同一份快照（snapshot dict），不重新计算。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from ..core.money import D

MONEY_FMT = "#,##0.00"
INT_FMT = "#,##0"
RATE_FMT = "0.0000"
_FORMULA_TRIGGERS = ("=", "+", "-", "@")
TITLE_FONT = Font(name="微软雅黑", size=14, bold=True)
HEAD_FONT = Font(name="微软雅黑", size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name="微软雅黑", size=10)
HEAD_FILL = PatternFill("solid", fgColor="3C2ECA")
ZEBRA_FILL = PatternFill("solid", fgColor="F3F3F7")
THIN = Side(style="thin", color="D0D0D8")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _num(value: Any) -> float:
    if value in (None, ""):
        return 0.0
    return float(D(value))


def _write_cell(ws, row: int, col: int, value: Any):
    """安全写入单元格，防止以 =/+/-/@ 开头的业务文本触发 Excel 公式注入。"""
    if isinstance(value, str) and value.startswith(_FORMULA_TRIGGERS):
        cell = ws.cell(row=row, column=col)
        cell.value = value
        cell.data_type = "s"
        cell.quotePrefix = True
        return cell
    return ws.cell(row=row, column=col, value=value)


def _sheet(
    wb: Workbook,
    title: str,
    headers: list[str],
    widths: list[int],
    rows: list[list[Any]],
    col_formats: dict[int, str] | None = None,
):
    col_formats = col_formats or {}
    ws = wb.create_sheet(title)
    for idx, head in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=idx, value=head)
        cell.font = HEAD_FONT
        cell.fill = HEAD_FILL
        cell.border = BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(idx)].width = widths[idx - 1]
    ws.row_dimensions[1].height = 30
    for r_idx, row in enumerate(rows, start=2):
        for c_idx, value in enumerate(row, start=1):
            cell = _write_cell(ws, r_idx, c_idx, value)
            cell.font = BODY_FONT
            cell.border = BORDER
            if isinstance(value, bool):
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif isinstance(value, int):
                cell.number_format = col_formats.get(c_idx, INT_FMT)
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif isinstance(value, float):
                cell.number_format = col_formats.get(c_idx, MONEY_FMT)
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            if r_idx % 2 == 0:
                cell.fill = ZEBRA_FILL
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(len(rows) + 1, 1)}"
    return ws


def export_excel(snapshot: dict[str, Any], path: str | Path) -> Path:
    wb = Workbook()
    wb.remove(wb.active)

    # ---- 基本信息 ----
    ws = wb.create_sheet("基本信息")
    ws["A1"] = "执行款核算与分配明细"
    ws["A1"].font = TITLE_FONT
    if (snapshot.get("export_state") or "draft") != "formal":
        ws["A2"] = "【草稿·待人工复核】本表仅供内部审查，不得作为正式分配方案对外出具"
        ws["A2"].font = Font(name="微软雅黑", size=10, bold=True, color="C00000")
    info = [
        ("快照编号", snapshot.get("snapshot_id", "")),
        ("导出状态", snapshot.get("export_state_label", "")),
        ("生成时间", snapshot.get("created_at", "")),
        ("核算截止日", snapshot.get("cutoff", "")),
        ("引擎版本", snapshot.get("engine_version", "")),
        ("规则版本", snapshot.get("rules_version", "")),
        ("程序版本", snapshot.get("app_version", "")),
        ("到位款项", _num((snapshot.get("distribution") or {}).get("request", {}).get("amount", "0"))),
        ("执行费（先扣除）", _num((snapshot.get("fee_summary") or {}).get("execution_fee", "0"))),
        ("诉讼费（先扣除）", _num((snapshot.get("fee_summary") or {}).get("court_costs", "0"))),
        ("可分配金额", _num(snapshot.get("distributable", "0"))),
        ("分配基数合计", _num(snapshot.get("basis_total", "0"))),
        ("清偿率", snapshot.get("settle_ratio", "")),
        ("债权余额合计", _num(snapshot.get("total_outstanding", "0"))),
        ("快照指纹", snapshot.get("payload_hash", "")),
    ]
    for i, (k, v) in enumerate(info, start=3):
        ws.cell(row=i, column=1, value=k).font = Font(name="微软雅黑", size=10, bold=True)
        cell = _write_cell(ws, i, 2, v)
        cell.font = BODY_FONT
        if isinstance(v, float):
            cell.number_format = MONEY_FMT
    ws.column_dimensions["A"].width = 18
    ws.column_dimensions["B"].width = 70

    # ---- 债权核算明细 ----
    headers = [
        "案号", "债权人", "判决本金", "诉讼费等费用", "一般债务利息",
        "加倍部分利息", "债权总额", "已清偿", "剩余本金", "剩余一般利息",
        "剩余加倍利息", "剩余债权合计", "优先权",
    ]
    rows = []
    for r in snapshot.get("results", []):
        rows.append(
            [
                r["case_no"],
                r["creditor"],
                _num(r["principal_in"]),
                _num(r["court_costs_in"]),
                _num(r["general_interest"]),
                _num(r["double_interest"]),
                _num(r["total_claim"]),
                _num(r["total_paid"]),
                _num(r["outstanding_principal"]),
                _num(r["outstanding_general_interest"]),
                _num(r["outstanding_double_interest"]),
                _num(r["total_outstanding"]),
                r.get("priority_type", "none"),
            ]
        )
    _sheet(wb, "债权核算明细", headers, [18, 16, 14, 14, 14, 14, 14, 12, 14, 14, 14, 14, 14], rows)

    # ---- 利息分段明细 ----
    headers = ["案号", "债权人", "起始日", "截止日", "天数", "计息基数", "年利率(%)",
               "一般利息", "加倍计息基数", "加倍计息天数", "扣除不计息天数", "加倍利息"]
    rows = []
    for r in snapshot.get("results", []):
        for it in r.get("intervals", []):
            rows.append([
                r["case_no"], r["creditor"], it["start"], it["end"], int(it["days"]),
                _num(it["principal_base"]), float(D(it["annual_rate"])) * 100,
                _num(it["general_interest"]), _num(it["double_base"]),
                int(it.get("double_days", it["days"])), int(it.get("excluded_days", 0)),
                _num(it["double_interest"]),
            ])
    _sheet(wb, "利息分段明细", headers, [18, 16, 12, 12, 8, 16, 12, 14, 16, 14, 14, 14], rows, col_formats={7: RATE_FMT})

    # ---- 清偿流水 ----
    headers = ["案号", "债权人", "清偿日期", "清偿金额", "方式",
               "冲抵费用", "冲抵一般利息", "冲抵本金", "冲抵加倍利息", "未分配"]
    rows = []
    for r in snapshot.get("results", []):
        for a in r.get("applications", []):
            rows.append([
                r["case_no"], r["creditor"], a["date"], _num(a["amount"]), a["kind"],
                _num(a["to_cost"]), _num(a["to_general_interest"]), _num(a["to_principal"]),
                _num(a["to_double_interest"]), _num(a["unapplied"]),
            ])
    _sheet(wb, "清偿流水", headers, [18, 16, 12, 14, 12, 12, 14, 12, 14, 12], rows)

    # ---- 分配结果 ----
    dist = snapshot.get("distribution")
    if dist:
        from .plan_content import detail_rows

        headers = [
            "序号", "案号", "申请执行人", "被执行人",
            "尚未清偿本金（元）", "诉讼费（元）", "执行费（元）", "分配金额（元）",
        ]
        rows = []
        for row in detail_rows(snapshot):
            rows.append([
                row["no"], row["case_no"], row["creditor"], row["debtor"],
                _num(row["principal"]),
                _num(row["court_costs"]) if row["court_costs"] else None,
                _num(row["execution_fee"]) if row["execution_fee"] else None,
                _num(row["amount"]),
            ])
        rows.append(["合计", "", "", "", None, None, None, _num(dist["allocated_total"])])
        ws = _sheet(wb, "分配结果", headers, [8, 22, 18, 22, 18, 14, 14, 16], rows)
        last = ws.max_row
        for c in range(1, 9):
            ws.cell(row=last, column=c).font = Font(name="微软雅黑", size=10, bold=True)

        # 分配口径
        start = last + 3
        ws.cell(row=start, column=1, value="分配口径").font = Font(name="微软雅黑", size=10, bold=True)
        req = dist.get("request", {})
        detail = [
            ("分配方式", req.get("mode_label", "")),
            ("分配基数", req.get("basis_label", "")),
            ("到位款项", _num(req.get("amount", "0"))),
            ("执行费（先扣除）", _num(req.get("execution_fee", "0"))),
            ("诉讼费（先扣除）", _num(req.get("court_costs", "0"))),
            ("费用合计", _num(req.get("fee_total", "0"))),
            ("费用所属案件", req.get("fee_case_no", "")),
            ("可分配金额", _num(dist.get("distributable", "0"))),
            ("分配基数合计", _num(dist.get("basis_total", "0"))),
            ("清偿率", dist.get("settle_ratio_percent", "")),
            ("已分配金额", _num(dist.get("allocated_total", "0"))),
            ("未分配余额", _num(dist.get("unallocated", "0"))),
            ("尾差规则", req.get("tie_break_label", req.get("tie_break", ""))),
            ("优先债权先行", "是" if req.get("settle_priority_first") else "否"),
        ]
        for i, (k, v) in enumerate(detail, start=start + 1):
            ws.cell(row=i, column=1, value=k).font = BODY_FONT
            cell = _write_cell(ws, i, 2, v)
            cell.font = BODY_FONT
            if isinstance(v, float):
                cell.number_format = MONEY_FMT
        step = start + len(detail) + 2
        ws.cell(row=step, column=1, value="分配过程").font = Font(name="微软雅黑", size=10, bold=True)
        for i, line in enumerate(dist.get("trace", []), start=step + 1):
            cell = _write_cell(ws, i, 1, line)
            cell.font = BODY_FONT
            cell.alignment = Alignment(wrap_text=True)

    # ---- 复核结果 ----
    review = snapshot.get("review")
    if review:
        headers = ["级别", "代码", "复核项", "说明", "对象"]
        rows = [
            [i.get("level_label", ""), i.get("code", ""), i.get("title", ""), i.get("detail", ""), i.get("subject", "")]
            for i in review.get("items", [])
        ]
        _sheet(wb, "复核结果", headers, [10, 24, 32, 56, 24], rows)

    # ---- 规则适用 ----
    headers = ["规则编号", "版本", "规则名称", "审查状态", "待确认项数", "法律依据"]
    rows = []
    for ev in snapshot.get("rule_evaluations", []):
        basis = "；".join(f"{b['source']}{b['article']}" for b in ev.get("legal_basis", []))
        rows.append([
            ev["rule_id"], ev["rule_version"], ev["title"], ev["status"],
            len(ev.get("pending_confirmations", [])), basis,
        ])
    _sheet(wb, "规则适用", headers, [12, 10, 40, 14, 12, 60], rows)

    # ---- 参数 ----
    headers = ["参数", "取值"]
    rows = [[k, (str(v) if not isinstance(v, (int, float)) else v)] for k, v in snapshot.get("params", {}).items()]
    _sheet(wb, "核算参数", headers, [28, 60], rows)

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out
