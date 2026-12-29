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
from .snapshot import validate_consistency
from .text_safety import clean_text

DRAFT_SHEET_BANNER = "草稿／待复核，不得作为正式分配方案使用"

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
    if isinstance(value, str):
        value = clean_text(value)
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
    problems = validate_consistency(snapshot)
    if problems:
        raise ValueError("快照一致性校验未通过，禁止导出：" + "；".join(problems))
    wb = Workbook()
    wb.remove(wb.active)

    # ---- 基本信息 ----
    ws = wb.create_sheet("基本信息")
    ws["A1"] = "执行款核算与分配明细"
    ws["A1"].font = TITLE_FONT
    dist_top = snapshot.get("distribution") or {}
    rec_top = dist_top.get("reconciliation") or {}
    gross_amount_top = (
        rec_top.get("gross_funds", "0")
        if dist_top.get("asset_mode") and rec_top
        else (dist_top.get("request") or {}).get("amount", "0")
    )
    info = [
        ("快照编号", snapshot.get("snapshot_id", "")),
        ("生成时间", snapshot.get("created_at", "")),
        ("核算截止日", snapshot.get("cutoff", "")),
        ("引擎版本", snapshot.get("engine_version", "")),
        ("规则版本", snapshot.get("rules_version", "")),
        ("程序版本", snapshot.get("app_version", "")),
        ("到位款项", _num(gross_amount_top)),
        ("执行费（先扣除）", _num((snapshot.get("fee_summary") or {}).get("execution_fee", "0"))),
        ("诉讼费（先扣除）", _num((snapshot.get("fee_summary") or {}).get("court_costs", "0"))),
        ("可分配金额", _num(snapshot.get("distributable", "0"))),
        ("分配基数合计", _num(snapshot.get("basis_total", "0"))),
        ("清偿率", snapshot.get("settle_ratio", "")),
        ("债权余额合计", _num(snapshot.get("total_outstanding", "0"))),
        ("快照指纹", snapshot.get("payload_hash", "")),
    ]
    if snapshot.get("draft"):
        info.insert(1, ("材料状态", "草稿／待复核：关键法律事实未核实，不得作为正式分配方案送达"))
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
        "加倍部分利息", "固定违约金", "连续违约金", "债权总额", "已清偿", "剩余本金", "剩余费用", "剩余一般利息",
        "剩余加倍利息", "剩余固定违约金", "剩余连续违约金", "剩余债权合计", "优先权",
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
                _num(r.get("fixed_penalty_in")),
                _num(r.get("continuous_penalty")),
                _num(r["total_claim"]),
                _num(r["total_paid"]),
                _num(r["outstanding_principal"]),
                _num(r.get("outstanding_costs")),
                _num(r["outstanding_general_interest"]),
                _num(r["outstanding_double_interest"]),
                _num(r.get("outstanding_fixed_penalty")),
                _num(r.get("outstanding_continuous_penalty")),
                _num(r["total_outstanding"]),
                r.get("priority_type", "none"),
            ]
        )
    _sheet(wb, "债权核算明细", headers, [18, 16] + [14] * 16, rows)

    # ---- 利息分段明细 ----
    headers = ["案号", "债权人", "起始日", "截止日", "天数", "计息基数", "年利率(%)",
               "一般利息", "加倍计息基数", "加倍利息", "连续违约金"]
    rows = []
    for r in snapshot.get("results", []):
        for it in r.get("intervals", []):
            rows.append([
                r["case_no"], r["creditor"], it["start"], it["end"], int(it["days"]),
                _num(it["principal_base"]), float(D(it["annual_rate"])) * 100,
                _num(it["general_interest"]), _num(it["double_base"]), _num(it["double_interest"]),
                _num(it.get("continuous_penalty")),
            ])
    _sheet(wb, "利息分段明细", headers, [18, 16, 12, 12, 8, 16, 12, 14, 16, 14, 14], rows, col_formats={7: RATE_FMT})

    # ---- 清偿流水 ----
    headers = ["案号", "债权人", "清偿日期", "清偿金额", "方式",
               "冲抵费用", "冲抵一般利息", "冲抵本金", "冲抵加倍利息",
               "冲抵固定违约金", "冲抵连续违约金", "未分配"]
    rows = []
    for r in snapshot.get("results", []):
        for a in r.get("applications", []):
            rows.append([
                r["case_no"], r["creditor"], a["date"], _num(a["amount"]), a["kind"],
                _num(a["to_cost"]), _num(a["to_general_interest"]), _num(a["to_principal"]),
                _num(a["to_double_interest"]), _num(a.get("to_fixed_penalty")),
                _num(a.get("to_continuous_penalty")), _num(a["unapplied"]),
            ])
    _sheet(wb, "清偿流水", headers, [18, 16, 12, 14, 12, 12, 14, 12, 14, 16, 16, 12], rows)

    # ---- 分配结果 ----
    dist = snapshot.get("distribution")
    if dist:
        from .plan_content import detail_rows

        headers = [
            "序号", "案号", "申请执行人", "被执行人",
            "尚未清偿本金（元）", "诉讼费（元）", "执行费（元）", "分配金额（元）",
            "剩余金钱债务（元）", "剩余加倍利息（元）",
            "普通分配·金钱债务（元）", "普通分配·加倍利息（元）",
            "本次发放金额（元）", "预留金额（元）", "发放状态",
        ]
        rows = []
        d_rows = detail_rows(snapshot)
        for row in d_rows:
            is_res = row.get("reserved_amount", D("0")) > 0 or row.get("payout_status") == "reserved"
            rows.append([
                row["no"], row["case_no"], row["creditor"], row["debtor"],
                _num(row["principal"]),
                _num(row["court_costs"]) if row["court_costs"] else None,
                _num(row["execution_fee"]) if row["execution_fee"] else None,
                _num(row["amount"]),
                _num(row["money_debt_before"]),
                _num(row["double_interest_before"]),
                _num(row["ordinary_money_debt_amount"]),
                _num(row["ordinary_double_interest_amount"]),
                _num(row["disbursed_amount"]),
                _num(row["reserved_amount"]),
                "预留（逾期未申请，不列为发放）" if is_res else "本次发放",
            ])
        total_p = sum((row["principal"] for row in d_rows), D("0"))
        total_c = sum((row["court_costs"] for row in d_rows), D("0"))
        total_f = sum((row["execution_fee"] for row in d_rows), D("0"))
        total_md = sum((row["money_debt_before"] for row in d_rows), D("0"))
        total_dbl = sum((row["double_interest_before"] for row in d_rows), D("0"))
        total_ord_md = sum((row["ordinary_money_debt_amount"] for row in d_rows), D("0"))
        total_ord_dbl = sum((row["ordinary_double_interest_amount"] for row in d_rows), D("0"))
        total_disbursed = sum((row["disbursed_amount"] for row in d_rows), D("0"))
        total_reserved = sum((row["reserved_amount"] for row in d_rows), D("0"))
        rows.append([
            "合计", "", "", "",
            _num(total_p),
            _num(total_c) if total_c else None,
            _num(total_f) if total_f else None,
            _num(dist["allocated_total"]),
            _num(total_md),
            _num(total_dbl),
            _num(total_ord_md),
            _num(total_ord_dbl),
            _num(total_disbursed),
            _num(total_reserved),
            "",
        ])
        ws = _sheet(wb, "分配结果", headers, [8, 22, 18, 22, 18, 14, 14, 16, 18, 18, 20, 20, 18, 16, 26], rows)
        last = ws.max_row
        for c in range(1, 16):
            ws.cell(row=last, column=c).font = Font(name="微软雅黑", size=10, bold=True)

        # 分配口径
        start = last + 3
        ws.cell(row=start, column=1, value="分配口径").font = Font(name="微软雅黑", size=10, bold=True)
        req = dist.get("request", {})
        rec_dist = dist.get("reconciliation") or {}
        gross_dist = rec_dist.get("gross_funds", "0") if dist.get("asset_mode") and rec_dist else req.get("amount", "0")
        reserved_str = dist.get("reserved_total", str(total_reserved))
        disbursed_str = dist.get("disbursed_total", str(total_disbursed))
        detail = [
            ("分配方式", req.get("mode_label", "")),
            ("分配基数", req.get("basis_label", "")),
            ("到位款项", _num(gross_dist)),
            ("执行费（先扣除）", _num(req.get("execution_fee", "0"))),
            ("诉讼费（先扣除）", _num(req.get("court_costs", "0"))),
            ("费用合计", _num(req.get("fee_total", "0"))),
            ("费用所属案件", req.get("fee_case_no", "")),
            ("可分配金额", _num(dist.get("distributable", "0"))),
            ("分配基数合计", _num(dist.get("basis_total", "0"))),
            ("清偿率", dist.get("settle_ratio_percent", "")),
            ("已分配金额", _num(dist.get("allocated_total", "0"))),
            ("本次发放合计", _num(disbursed_str)),
            ("预留份额合计（逾期未申请，不列为发放）", _num(reserved_str)),
            ("未分配余额", _num(dist.get("unallocated", "0"))),
            ("尾差规则", req.get("tie_break_label", req.get("tie_break", ""))),
            ("优先债权先行", "是" if req.get("settle_priority_first") else "否"),
        ]
        if req.get("basis") == "money_debt":
            detail.extend([
                ("第一段·金钱债务基数", _num(dist.get("ordinary_money_debt_basis", "0"))),
                ("第一段·金钱债务分配", _num(dist.get("ordinary_money_debt_allocated", "0"))),
                ("第一段·清偿率", dist.get("stage1_settle_ratio_percent", "")),
                ("第二段·加倍利息基数", _num(dist.get("ordinary_double_basis", "0"))),
                ("第二段·加倍利息分配", _num(dist.get("ordinary_double_allocated", "0"))),
                ("第二段·清偿率", dist.get("stage2_settle_ratio_percent", "")),
            ])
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
        if ev.get("authority") == "internal_reference":
            basis = "（内部办案参考，不得作为法律依据写入分配方案）"
        else:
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

    # ---- 执行款总表 ----
    rec = dist.get("reconciliation") if isinstance(dist, dict) else None
    rec = rec or {}
    req_d = (dist.get("request") or {}) if isinstance(dist, dict) else {}
    summary_rows: list[tuple[str, Any, str]] = []
    if dist:
        res_sum_val = dist.get("reserved_total", rec.get("reserved_total", "0"))
        disb_sum_val = dist.get("disbursed_total", rec.get("disbursed_total", dist.get("allocated_total", "0")))
        if dist.get("asset_mode"):
            funds_snap = snapshot.get("funds") or []
            common_gross_val = (
                rec.get("common_gross")
                if "common_gross" in rec
                else str(sum((D(f.get("amount", "0")) for f in funds_snap if f.get("source_type") == "common"), D("0")))
            )
            summary_rows = [
                ("到位资金合计", _num(rec.get("gross_funds", "0")), "普通到账款 + 标的物处置到账 + 来源不明款项"),
                ("普通到账款合计", _num(common_gross_val), "权属明确的普通到账/扣划款项"),
                ("标的物处置到账合计", _num(rec.get("asset_gross", "0")), ""),
                ("来源不明款项", _num(rec.get("unknown_source_amount", "0")), "未参与分配，待核实"),
                ("标的物处置费用", _num(rec.get("asset_expenses", "0")), "在标的物层面优先扣除"),
                ("执行费、诉讼费（实际扣除）", _num(rec.get("fee_deducted", "0")), "从可分配资金池优先扣除"),
                ("优先受偿合计", _num(rec.get("priority_paid", "0")), "各标的物分别按顺位计算"),
                ("普通债权分配合计", _num(rec.get("ordinary_allocated", dist.get("ordinary_allocated", "0"))), ""),
                ("可分配合计", _num(rec.get("distributable", "0")), "含优先受偿部分"),
                ("已分配合计", _num(rec.get("allocated_total", "0")), "含本次发放与预留份额"),
                ("本次发放合计", _num(disb_sum_val), "实际列为本次发放金额"),
                ("预留份额合计（逾期未申请，不列为发放）", _num(res_sum_val), "内部办案参考：标记为预留、不列为发放"),
                ("未分配余额", _num(rec.get("unallocated", "0")), "可分配 − 已分配"),
                ("暂不分配余额（标的物剩余）", _num(rec.get("held_remainder", "0")), "归属未确认、经确认不并入或第三人担保余额"),
                ("归属未定滞留款", _num(rec.get("unattributed_total", "0")), "责任关系未确认、权属/份额未核实或归属主体不明"),
                ("资金闭合差异", _num(rec.get("delta", "0")), "应为 0.00"),
            ]
        else:
            summary_rows = [
                ("到位款项", _num(req_d.get("amount", "0")), ""),
                ("执行费、诉讼费（先扣除）", _num(req_d.get("fee_total", "0")), ""),
                ("可分配合计", _num(dist.get("distributable", "0")), ""),
                ("已分配合计", _num(dist.get("allocated_total", "0")), "含本次发放与预留份额"),
                ("本次发放合计", _num(disb_sum_val), "实际列为本次发放金额"),
                ("预留份额合计（逾期未申请，不列为发放）", _num(res_sum_val), "内部办案参考：标记为预留、不列为发放"),
                ("未分配余额", _num(dist.get("unallocated", "0")), ""),
            ]
    ws_sum = wb.create_sheet("执行款总表")
    ws_sum["A1"] = "执行款总表"
    ws_sum["A1"].font = TITLE_FONT
    ws_sum["A3"] = "项目"
    ws_sum["B3"] = "金额 / 数值"
    ws_sum["C3"] = "说明"
    for c in range(1, 4):
        ws_sum.cell(row=3, column=c).font = HEAD_FONT
        ws_sum.cell(row=3, column=c).fill = HEAD_FILL
    for i, (label, value, note) in enumerate(summary_rows, start=4):
        ws_sum.cell(row=i, column=1, value=label).font = BODY_FONT
        cell = ws_sum.cell(row=i, column=2, value=value)
        cell.font = BODY_FONT
        cell.number_format = MONEY_FMT
        ws_sum.cell(row=i, column=3, value=note).font = BODY_FONT
    ws_sum.column_dimensions["A"].width = 30
    ws_sum.column_dimensions["B"].width = 18
    ws_sum.column_dimensions["C"].width = 48

    # ---- 资金来源明细 ----
    fund_rows = []
    for idx, f in enumerate(snapshot.get("funds") or [], start=1):
        fund_rows.append(
            [
                idx,
                f.get("source_id", ""),
                f.get("source_type_label", f.get("source_type", "")),
                f.get("source_name", ""),
                _num(f.get("amount", "0")),
                f.get("debtor", ""),
                f.get("asset_id", ""),
                f.get("verify_status_label") or ("已核实" if f.get("verified") else "待核实"),
                f.get("note", ""),
            ]
        )
    _sheet(
        wb,
        "资金来源明细",
        ["序号", "来源编号", "来源类型", "具体来源", "金额", "对应被执行人", "关联标的物", "核实状态", "说明"],
        [6, 18, 22, 22, 16, 16, 20, 14, 30],
        fund_rows,
    )

    # ---- 执行标的物明细 ----
    asset_meta = {a.get("asset_id"): a for a in snapshot.get("assets") or []}
    asset_rows = []
    for idx, a in enumerate((dist.get("asset_results") or []) if isinstance(dist, dict) else [], start=1):
        meta = asset_meta.get(a.get("asset_id"), {})
        dest = {
            "common_pool": "已确认并入普通分配",
            "held_unconfirmed": "归属未确认，暂不分配",
            "held_declined": "经确认不并入普通分配",
            "held_co_owned_unconfirmed": "共同财产份额未核实，暂不分配",
            "held_third_party": "第三人担保剩余款项归物保人所有",
            "held_unattributed": "归属或权属未核实，暂不分配",
            "none": "无剩余款项",
        }.get(a.get("remainder_destination", "none"), "")
        asset_rows.append(
            [
                idx,
                a.get("asset_id", ""),
                a.get("asset_name", ""),
                meta.get("asset_type", a.get("asset_type", "")),
                a.get("debtor", ""),
                _num(meta.get("disposal_amount", 0)) if meta.get("disposal_amount") not in (None, "") else None,
                _num(a.get("gross_received", "0")),
                _num(a.get("expense_total", "0")),
                _num(a.get("net_proceeds", "0")),
                _num(a.get("priority_paid_total", "0")),
                _num(a.get("remainder", "0")),
                dest,
                "已核对" if meta.get("verified") else "未核对",
            ]
        )
    _sheet(
        wb,
        "执行标的物明细",
        ["序号", "标的物编号", "标的物名称", "类型", "归属被执行人", "成交金额", "实际到账",
         "处置费用", "净处置款", "优先受偿合计", "剩余款项", "剩余款项处理", "核对状态"],
        [6, 22, 20, 14, 14, 14, 14, 14, 14, 14, 14, 24, 10],
        asset_rows,
    )

    # ---- 优先权明细 ----
    prio_rows = []
    for a in (dist.get("asset_results") or []) if isinstance(dist, dict) else []:
        for p in a.get("priorities") or []:
            prio_rows.append(
                [
                    a.get("asset_name", ""),
                    p.get("priority_rank", ""),
                    p.get("case_no", ""),
                    p.get("creditor", ""),
                    p.get("priority_type", ""),
                    _num(p.get("cap", "0")),
                    _num(p.get("paid", "0")),
                    "预留（逾期未申请，不列为发放）" if p.get("reserved") else "本次发放",
                ]
            )
    _sheet(
        wb,
        "优先权明细",
        ["标的物", "顺位", "案号", "申请执行人", "优先权类型", "优先受偿限额", "实际优先受偿", "发放状态"],
        [22, 8, 20, 18, 14, 16, 16, 26],
        prio_rows,
    )

    # ---- 余额校验 ----
    if isinstance(dist, dict):
        lines = dist.get("lines") or []
        sum_lines = sum((_num(l.get("total", "0")) for l in lines), 0.0)
        sum_before = sum((_num(l.get("remaining_before", "0")) for l in lines), 0.0)
        sum_offset = sum((_num(l.get("fee_offset", "0")) for l in lines), 0.0)
        sum_after = sum((_num(l.get("remaining_after", "0")) for l in lines), 0.0)
        sum_reserved = sum((_num(l.get("reserved_amount", "0")) for l in lines), 0.0)
        reserved_total = _num(dist.get("reserved_total", sum_reserved))
        disbursed_total = _num(dist.get("disbursed_total", round(_num(dist.get("allocated_total", "0")) - reserved_total, 2)))
        allocated_total = _num(dist.get("allocated_total", "0"))
        distributable = _num(dist.get("distributable", "0"))
        unallocated = _num(dist.get("unallocated", "0"))
        def _res(ok: bool) -> str:
            return "一致" if ok else "不一致"
        checks = [
            ["分配合计", allocated_total, round(sum_lines, 2), round(sum_lines - allocated_total, 2), _res(abs(sum_lines - allocated_total) < 0.005)],
            ["发放与预留闭合", allocated_total, round(disbursed_total + reserved_total, 2), round(disbursed_total + reserved_total - allocated_total, 2), _res(abs(disbursed_total + reserved_total - allocated_total) < 0.005)],
            ["可分配闭合", distributable, round(allocated_total + unallocated, 2), round(allocated_total + unallocated - distributable, 2), _res(abs(allocated_total + unallocated - distributable) < 0.005)],
            ["债权余额闭合", round(sum_before, 2), round(allocated_total + sum_offset + sum_after, 2), round(allocated_total + sum_offset + sum_after - sum_before, 2), _res(abs(allocated_total + sum_offset + sum_after - sum_before) < 0.005)],
        ]
        if dist.get("asset_mode"):
            gross_val = _num(rec.get("gross_funds", "0"))
            funds_snap = snapshot.get("funds") or []
            common_val = _num(rec.get("common_gross")) if "common_gross" in rec else sum((_num(f.get("amount", "0")) for f in funds_snap if f.get("source_type") == "common"), 0.0)
            src_sum = round(common_val + _num(rec.get("asset_gross", "0")) + _num(rec.get("unknown_source_amount", "0")), 2)
            uses_sum = round(
                _num(rec.get("asset_expenses", "0"))
                + _num(rec.get("fee_deducted", "0"))
                + allocated_total
                + unallocated
                + _num(rec.get("held_remainder", "0"))
                + _num(rec.get("unknown_source_amount", "0"))
                + _num(rec.get("unattributed_total", "0")),
                2,
            )
            delta = _num(rec.get("delta", "0"))
            checks.append(["资金来源闭合", gross_val, src_sum, round(src_sum - gross_val, 2), _res(abs(src_sum - gross_val) < 0.005)])
            checks.append(["资金去向闭合", gross_val, uses_sum, round(uses_sum - gross_val, 2), _res(abs(uses_sum - gross_val) < 0.005)])
            checks.append(["资金闭合差异", 0.0, delta, delta, _res(abs(delta) < 0.005)])
        check_ws = _sheet(
            wb,
            "余额校验",
            ["校验项", "应有金额", "实际金额", "差异", "结果"],
            [26, 16, 16, 12, 10],
            checks,
        )
        for r in range(2, check_ws.max_row + 1):
            if check_ws.cell(row=r, column=5).value != "一致":
                check_ws.cell(row=r, column=5).font = Font(name="微软雅黑", size=10, bold=True, color="C00000")

    # ---- 草稿显著标记：所有工作表页眉 + 基本信息首行 ----
    if snapshot.get("draft"):
        for ws in wb.worksheets:
            ws.oddHeader.center.text = DRAFT_SHEET_BANNER
            ws.oddHeader.center.size = 11
            ws.oddHeader.center.color = "C00000"

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out
