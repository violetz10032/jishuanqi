"""分配方案与评议笔录的正文内容。

Word（python-docx）与 docx_lite（纯标准库）两条导出路径共用本模块生成的内容块，
避免两种格式的正文出现差异。

内容块是纯数据：{"kind": ..., ...}，渲染由各导出器负责。
排版结构参照承办人提供的《执行财产分配方案》参考文稿。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from ..core.calendar_utils import cn_date
from ..core.money import D, fmt
from . import legal_texts

TOTAL_FOOTER = "以下无正文"

DRAFT_BANNER = "【草稿／待复核，不得作为正式分配方案使用】"
DRAFT_FULL = "草稿／待复核，不得作为正式分配方案使用"

KEY_FACT_LABELS = {
    "bankruptcy_accepted": "被执行人是否已被裁定受理破产",
    "cross_criminal": "是否涉及刑事裁判涉财产执行",
}

REMAINDER_DEST_LABELS = {
    "common_pool": "已确认并入普通分配资金池",
    "held_unconfirmed": "归属未确认，暂不分配（待复核）",
    "held_declined": "经确认不并入本次普通分配，暂不分配",
    "held_co_owned_unconfirmed": "共同财产份额未核实，暂不分配（待复核）",
    "held_third_party": "第三人担保剩余款项归物保人所有，不并入普通分配",
    "held_unattributed": "归属或权属未核实，暂不分配（待复核）",
    "none": "无剩余款项",
}


def _is_enhanced(snapshot: dict[str, Any]) -> bool:
    """是否使用「多标的物/多被执行人」增强版方案结构（旧单池快照保持原版式）。"""
    return bool(
        snapshot.get("asset_mode")
        or snapshot.get("assets")
        or snapshot.get("liabilities")
        or snapshot.get("funds")
    )


def _snapshot_parts(snapshot: dict[str, Any], court: str, debtor: str) -> dict[str, Any]:
    results = snapshot.get("results") or []
    cases = snapshot.get("cases") or []
    dist = snapshot.get("distribution") or {}
    req = dist.get("request") or {}
    meta = snapshot.get("meta") or {}
    first_case = cases[0] if cases else {}
    return {
        "results": results,
        "cases": cases,
        "dist": dist,
        "req": req,
        "meta": meta,
        "debtor": debtor or first_case.get("debtor") or "被执行人",
        "court": court or first_case.get("court") or "",
    }


def _doc_date(snapshot: dict[str, Any], meta: dict[str, Any]) -> str:
    raw = (
        meta.get("document_date")
        or snapshot.get("cutoff")
        or str(snapshot.get("created_at", ""))[:10]
    )
    try:
        return cn_date(date.fromisoformat(raw))
    except ValueError:
        return cn_date(datetime.now().date())


def detail_rows(snapshot: dict[str, Any], debtor: str = "") -> list[dict[str, Any]]:
    """分配明细表的数据行：每条债权一行，同案费用不重复计入。"""
    ctx = _snapshot_parts(snapshot, "", debtor)
    results, cases, dist, req = ctx["results"], ctx["cases"], ctx["dist"], ctx["req"]
    fee_case = req.get("fee_case_no") or ""
    case_by_no = {c.get("case_no"): c for c in cases}
    paid = {line["claim_id"]: D(line["total"]) for line in dist.get("lines") or []}
    line_map = {line["claim_id"]: line for line in dist.get("lines") or []}
    seen_cases: set[str] = set()

    rows: list[dict[str, Any]] = []
    for index, r in enumerate(results, start=1):
        case_no = r["case_no"]
        case = case_by_no.get(case_no, {})
        first_in_case = case_no not in seen_cases
        seen_cases.add(case_no)

        claim_cost = D(r.get("court_costs_in", "0"))
        case_fee = D(case.get("execution_fee", "0")) if first_in_case else D("0")
        if first_in_case and fee_case and case_no == fee_case:
            # 参考文稿中优先收取的执行费、受理费归属在扣划来源案件首行展示，避免同案多债权重复累加
            claim_cost = max(claim_cost, D(req.get("court_costs", "0")))
            case_fee = max(case_fee, D(req.get("execution_fee", "0")))
        line = line_map.get(r["claim_id"], {})
        money_debt_val = (
            D(line["money_debt_before"])
            if "money_debt_before" in line
            else max(D("0"), D(r.get("total_outstanding", "0")) - D(r.get("outstanding_double_interest", "0")))
        )
        double_val = (
            D(line["double_interest_before"])
            if "double_interest_before" in line
            else D(r.get("outstanding_double_interest", "0"))
        )
        rows.append(
            {
                "no": index,
                "case_no": case_no,
                "creditor": r["creditor"],
                "debtor": case.get("debtor") or ctx["debtor"],
                "principal": D(r["outstanding_principal"]),
                "court_costs": claim_cost,
                "execution_fee": case_fee,
                "amount": paid.get(r["claim_id"], D("0")),
                "money_debt_before": money_debt_val,
                "double_interest_before": double_val,
                "ordinary_money_debt_amount": D(line.get("ordinary_money_debt_amount", "0")),
                "ordinary_double_interest_amount": D(line.get("ordinary_double_interest_amount", "0")),
                "reserved_amount": D(line.get("reserved_amount", "0")),
                "disbursed_amount": D(line.get("disbursed_amount", line.get("total", "0"))),
                "payout_status": line.get("payout_status", "payout"),
            }
        )
    return rows


def _money_or_blank(value: Any) -> str:
    """金额为 0 时留空，与实务表格的填写习惯一致。"""
    amount = D(value)
    return "" if amount == 0 else fmt(amount)


def _detail_table(rows: list[dict[str, Any]]) -> dict[str, Any]:
    has_reserved = any(
        r.get("reserved_amount", D("0")) > 0 or r.get("payout_status") == "reserved"
        for r in rows
    )
    if not has_reserved:
        headers = [
            "序号",
            "案号",
            "申请执行人",
            "被执行人",
            "尚未清偿本金（元）",
            "诉讼费（元）",
            "执行费（元）",
            "分配金额（元）",
        ]
        body = [
            [
                str(r["no"]),
                r["case_no"],
                r["creditor"],
                r["debtor"],
                fmt(r["principal"]),
                _money_or_blank(r["court_costs"]),
                _money_or_blank(r["execution_fee"]),
                fmt(r["amount"]),
            ]
            for r in rows
        ]
        body.append(
            [
                "合计",
                "",
                "",
                "",
                fmt(sum((r["principal"] for r in rows), D("0"))),
                _money_or_blank(sum((r["court_costs"] for r in rows), D("0"))),
                _money_or_blank(sum((r["execution_fee"] for r in rows), D("0"))),
                fmt(sum((r["amount"] for r in rows), D("0"))),
            ]
        )
        return {"kind": "table", "headers": headers, "rows": body,
                "widths": [0.7, 2.9, 1.5, 1.9, 2.2, 1.7, 1.7, 2.1], "align": "center"}

    headers = [
        "序号",
        "案号",
        "申请执行人",
        "被执行人",
        "尚未清偿本金（元）",
        "诉讼费（元）",
        "执行费（元）",
        "本次发放金额（元）",
        "款项状态／预留说明",
    ]
    body = []
    for r in rows:
        is_res = r.get("reserved_amount", D("0")) > 0 or r.get("payout_status") == "reserved"
        status_note = (
            f"预留 {fmt(r['reserved_amount'])} 元（逾期未申请，不列为发放）"
            if is_res
            else "本次发放"
        )
        body.append(
            [
                str(r["no"]),
                r["case_no"],
                r["creditor"],
                r["debtor"],
                fmt(r["principal"]),
                _money_or_blank(r["court_costs"]),
                _money_or_blank(r["execution_fee"]),
                fmt(r["disbursed_amount"]),
                status_note,
            ]
        )
    total_reserved = sum((r["reserved_amount"] for r in rows), D("0"))
    body.append(
        [
            "合计",
            "",
            "",
            "",
            fmt(sum((r["principal"] for r in rows), D("0"))),
            _money_or_blank(sum((r["court_costs"] for r in rows), D("0"))),
            _money_or_blank(sum((r["execution_fee"] for r in rows), D("0"))),
            fmt(sum((r["disbursed_amount"] for r in rows), D("0"))),
            f"另预留合计 {fmt(total_reserved)} 元",
        ]
    )
    return {"kind": "table", "headers": headers, "rows": body,
            "widths": [0.6, 2.5, 1.35, 1.45, 1.9, 1.35, 1.35, 1.8, 2.4], "align": "center"}


def _principle_clause(dist: dict[str, Any], req: dict[str, Any]) -> str:
    """根据实际分配方式与优先债权受偿情况生成分配原则表述。"""
    priority_paid = sum((D(l.get("priority_amount", "0")) for l in dist.get("lines") or []), D("0"))
    prefix = "依法先行清偿享有优先受偿权的债权后，" if priority_paid > 0 else ""
    mode = req.get("mode") or "proportional"
    if mode == "sequential":
        body = "对于普通债权，按照执行法院采取查封、扣押、冻结等执行措施的先后顺序依次受偿"
    elif mode == "custom":
        body = "按照经审查确认的自定义比例或金额方案进行分配"
    else:
        basis = req.get("basis") or "money_debt"
        if basis == "money_debt":
            body = (
                "以各债权人尚未清偿的判决确定金钱债务（本金、一般债务利息及费用）为基数按比例分配；"
                "金钱债务清偿完毕后仍有剩余的，再以各债权人剩余加倍部分债务利息为基数按比例分配"
            )
        elif basis == "principal":
            body = "以申请执行案件尚未清偿的本金为基数按比例分配"
        else:
            body = "以各债权人尚未清偿的债权总额为基数按比例分配"
    return prefix + body


def _sections(snapshot: dict[str, Any], court: str, debtor: str) -> list[dict[str, Any]]:
    """方案正文的第一至第四部分（评议笔录复用同样内容）。"""
    ctx = _snapshot_parts(snapshot, court, debtor)
    rows = detail_rows(snapshot, debtor)
    dist, req = ctx["dist"], ctx["req"]
    name = ctx["debtor"]

    blocks: list[dict[str, Any]] = []

    # 一、案件情况及财产执行情况
    blocks.append({"kind": "head", "text": f"一、涉及{name}的案件情况及财产执行情况"})
    total_principal = sum((r["principal"] for r in rows), D("0"))
    unique_cases = len({r["case_no"] for r in rows})
    count_desc = (
        f"{unique_cases}件"
        if unique_cases == len(rows)
        else f"{unique_cases}件（涉及债权{len(rows)}笔）"
    )
    blocks.append(
        {
            "kind": "para",
            "text": (
                f"（一）本院执行的以{name}为被执行人的尚未执行完毕的案件共{count_desc}，"
                f"尚未清偿债务本金{fmt(total_principal)}元。具体如下："
            ),
        }
    )
    for r in rows:
        blocks.append(
            {
                "kind": "para",
                "text": (
                    f"{r['no']}、{r['case_no']}申请执行人{r['creditor']}与被执行人"
                    f"{r['debtor']}一案，尚未清偿本金{fmt(r['principal'])}元；"
                ),
            }
        )

    if dist:
        amount = fmt(req.get("amount", "0"))
        fee_case = req.get("fee_case_no") or ""
        if fee_case:
            text = (
                f"（二）现执行到位金额{amount}元。通过{fee_case}案件扣划被执行人{name}的款项"
                f"{amount}元。"
            )
        else:
            text = f"（二）现执行到位金额{amount}元。"
    else:
        text = "（二）尚未录入执行到位金额。"
    blocks.append({"kind": "para", "text": text})

    # 二、分配原则
    blocks.append({"kind": "head", "text": "二、分配原则"})
    if dist:
        basis_text = _principle_clause(dist, req)
        blocks.append(
            {
                "kind": "para",
                "text": f"执行所得款优先扣除诉讼费、执行费；{basis_text}。",
            }
        )
    else:
        blocks.append({"kind": "para", "text": "本次仅完成债权核算，尚未生成分配结果。"})

    # 三、可分配金额及清偿比例
    blocks.append({"kind": "head", "text": "三、可分配金额及清偿比例"})
    if dist:
        fee_total = D(req.get("fee_total", "0"))
        distributable = D(dist.get("distributable", "0"))
        basis_total = D(dist.get("basis_total", "0"))
        ordinary_pool = D(dist.get("ordinary_pool", str(distributable)))
        priority_paid = sum((D(l.get("priority_amount", "0")) for l in dist.get("lines") or []), D("0"))
        ratio = dist.get("settle_ratio_percent", "")
        mode = req.get("mode") or "proportional"
        fee_case = req.get("fee_case_no") or ""
        lead = f"{fee_case}执行案件" if fee_case else "本案执行所得款"
        sentence = (
            f"{lead}被执行人应承担的执行费{fmt(req.get('execution_fee', '0'))}元、"
            f"案件受理费{fmt(req.get('court_costs', '0'))}元，此次分配中优先收取，"
            f"合计{fmt(fee_total)}元。剩余可分配金额为：{fmt(distributable)}元。"
        )
        if priority_paid > 0:
            sentence += f"其中优先债权先行受偿{fmt(priority_paid)}元，剩余普通债权可分配金额为{fmt(ordinary_pool)}元。"
        if mode == "proportional" and ratio:
            s1_basis = D(dist.get("ordinary_money_debt_basis", "0"))
            s1_alloc = D(dist.get("ordinary_money_debt_allocated", "0"))
            s2_basis = D(dist.get("ordinary_double_basis", "0"))
            s2_alloc = D(dist.get("ordinary_double_allocated", "0"))
            s1_pct = dist.get("stage1_settle_ratio_percent", "")
            s2_pct = dist.get("stage2_settle_ratio_percent", "")
            if req.get("basis") == "money_debt" and s2_alloc > 0:
                sentence += (
                    f"普通债权分两段清偿：第一段金钱债务基数合计{fmt(s1_basis)}元，"
                    f"分配{fmt(s1_alloc)}元（清偿率{s1_pct or '—'}）；"
                    f"第二段加倍部分债务利息基数合计{fmt(s2_basis)}元，"
                    f"分配{fmt(s2_alloc)}元（清偿率{s2_pct or '—'}）。"
                )
            else:
                # 算式直接取引擎实际使用的基数和分配额，保证与明细表、清偿率一致
                ord_basis = D(dist.get("ordinary_basis_total", "0"))
                ord_alloc = D(dist.get("ordinary_allocated", "0"))
                if ord_basis > 0 and ord_alloc > 0:
                    head = "普通债权" if priority_paid > 0 else ""
                    sentence += (
                        f"{head}参与分配基数合计为：{fmt(ord_basis)}元。"
                        f"{head}清偿率为{fmt(ord_alloc)}÷{fmt(ord_basis)}≈{ratio}。"
                    )
            left = D(dist.get("unallocated", "0"))
            if left > 0:
                sentence += f"尚有未分配余额{fmt(left)}元。"
        elif mode == "sequential":
            sentence += (
                f"按执行措施先后顺序分配合计{fmt(dist.get('allocated_total', '0'))}元，"
                f"未分配余额{fmt(dist.get('unallocated', '0'))}元。"
            )
        elif mode == "custom":
            sentence += (
                f"按自定义方案实际分配合计{fmt(dist.get('allocated_total', '0'))}元，"
                f"未分配余额{fmt(dist.get('unallocated', '0'))}元。"
            )
        reserved_total = D(dist.get("reserved_total", "0"))
        if reserved_total > 0:
            disbursed_total = D(dist.get("disbursed_total", str(D(dist.get("allocated_total", "0")) - reserved_total)))
            sentence += (
                f"本次实际发放合计{fmt(disbursed_total)}元，"
                f"预留份额合计{fmt(reserved_total)}元（标记为「预留」，不列为本次发放）。"
            )
        blocks.append({"kind": "para", "text": sentence})
    else:
        blocks.append({"kind": "para", "text": "（待生成分配结果后填写）"})

    # 四、分配明细表
    blocks.append({"kind": "head", "text": f"四、涉被执行人{name}执行款分配明细表"})
    blocks.append(_detail_table(rows))
    return blocks


def _claim_review_table(snapshot: dict[str, Any]) -> dict[str, Any]:
    """债权审查表：每条债权一行（核算结果 + 优先权标签）。"""
    from ..core.models import PRIORITY_LABELS

    case_by_no = {c.get("case_no"): c for c in snapshot.get("cases") or []}
    headers = [
        "序号", "案号", "申请执行人", "被执行人", "判决本金", "费用", "一般利息",
        "加倍利息", "已清偿", "剩余债权", "优先权",
    ]
    body: list[list[str]] = []
    for idx, r in enumerate(snapshot.get("results") or [], start=1):
        case = case_by_no.get(r.get("case_no"), {})
        body.append(
            [
                str(idx),
                str(r.get("case_no", "")),
                str(r.get("creditor", "")),
                str(case.get("debtor", "") or r.get("debtor", "")),
                fmt(r.get("principal_in", "0")),
                _money_or_blank(r.get("court_costs_in", "0")),
                _money_or_blank(r.get("general_interest", "0")),
                _money_or_blank(r.get("double_interest", "0")),
                _money_or_blank(r.get("total_paid", "0")),
                fmt(r.get("total_outstanding", "0")),
                PRIORITY_LABELS.get(r.get("priority_type", "none"), "无"),
            ]
        )
    if body:
        body.append(
            [
                "合计", "", "", "", "", "", "", "", "",
                fmt(sum((D(r.get("total_outstanding", "0")) for r in snapshot.get("results") or []), D("0"))),
                "",
            ]
        )
    return {
        "kind": "table",
        "headers": headers,
        "rows": body,
        "widths": [0.6, 1.7, 1.25, 1.25, 2.0, 1.35, 1.7, 1.6, 1.5, 1.9, 1.35],
        "align": "center",
    }


def _asset_table(snapshot: dict[str, Any]) -> dict[str, Any]:
    headers = [
        "序号", "标的物", "类型", "归属被执行人", "成交金额", "实际到账", "处置费用",
        "净处置款", "优先受偿", "剩余款项", "剩余款项处理",
    ]
    from ..core.models import ASSET_TYPE_LABELS

    asset_meta = {a.get("asset_id"): a for a in snapshot.get("assets") or []}
    body: list[list[str]] = []
    for idx, a in enumerate((snapshot.get("distribution") or {}).get("asset_results") or [], start=1):
        meta = asset_meta.get(a.get("asset_id"), {})
        disposal_raw = meta.get("disposal_amount")
        disposal_text = fmt(disposal_raw) if disposal_raw not in (None, "") else "—"
        body.append(
            [
                str(idx),
                str(a.get("asset_name", "")),
                ASSET_TYPE_LABELS.get(a.get("asset_type", ""), str(a.get("asset_type", ""))),
                str(a.get("debtor", "")),
                disposal_text,
                fmt(a.get("gross_received", "0")),
                _money_or_blank(a.get("expense_total", "0")),
                fmt(a.get("net_proceeds", "0")),
                _money_or_blank(a.get("priority_paid_total", "0")),
                _money_or_blank(a.get("remainder", "0")),
                REMAINDER_DEST_LABELS.get(a.get("remainder_destination", "none"), ""),
            ]
        )
    return {
        "kind": "table",
        "headers": headers,
        "rows": body,
        "widths": [0.5, 1.8, 1.15, 1.2, 1.8, 1.8, 1.4, 1.8, 1.5, 1.5, 1.9],
        "align": "center",
    }


def _fund_source_table(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """资金来源明细表（逐笔列示普通到账、来源不明及登记的标的物来源）。"""
    funds = snapshot.get("funds") or []
    if not funds:
        return None
    headers = ["序号", "来源编号", "来源类型/说明", "对应被执行人", "关联标的物", "金额（元）", "核实状态"]
    rows: list[list[str]] = []
    for idx, f in enumerate(funds, start=1):
        label = f.get("source_name") or f.get("source_type_label") or f.get("source_type", "")
        rows.append(
            [
                str(idx),
                str(f.get("source_id", "")),
                str(label),
                str(f.get("debtor", "") or "—"),
                str(f.get("asset_id", "") or "—"),
                fmt(f.get("amount", "0")),
                str(f.get("verify_status_label") or ("已核实" if f.get("verified") else "待核实")),
            ]
        )
    return {
        "kind": "table",
        "headers": headers,
        "rows": rows,
        "widths": [0.7, 2.0, 2.8, 1.7, 1.9, 2.0, 1.5],
        "align": "center",
    }


def _priority_table(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    from ..core.models import PRIORITY_LABELS

    all_items = [
        (a, p)
        for a in (snapshot.get("distribution") or {}).get("asset_results") or []
        for p in a.get("priorities") or []
    ]
    if not all_items:
        return None
    has_reserved = any(bool(p.get("reserved")) for _a, p in all_items)
    rows: list[list[str]] = []
    for a, p in all_items:
        row = [
            str(len(rows) + 1),
            str(a.get("asset_name", "")),
            str(p.get("priority_rank", "")),
            str(p.get("case_no", "")),
            str(p.get("creditor", "")),
            PRIORITY_LABELS.get(p.get("priority_type", ""), str(p.get("priority_type", ""))),
            fmt(p.get("cap", "0")),
            fmt(p.get("paid", "0")),
        ]
        if has_reserved:
            row.append("预留（逾期未申请，不列为发放）" if p.get("reserved") else "本次发放")
        rows.append(row)
    total_row = ["合计", "", "", "", "", "", "", fmt(sum((D(r[7]) for r in rows), D("0")))]
    if has_reserved:
        res_sum = sum((D(p.get("paid", "0")) for _a, p in all_items if p.get("reserved")), D("0"))
        total_row.append(f"含预留 {fmt(res_sum)} 元")
        headers = ["序号", "标的物", "顺位", "案号", "申请执行人", "优先权类型", "优先受偿限额", "优先受偿额", "款项状态"]
        widths = [0.6, 1.85, 0.7, 1.65, 1.35, 1.45, 1.45, 1.45, 1.8]
    else:
        headers = ["序号", "标的物", "顺位", "案号", "申请执行人", "优先权类型", "优先受偿限额", "本次优先受偿"]
        widths = [0.7, 2.2, 0.8, 1.9, 1.6, 1.7, 1.7, 1.7]
    rows.append(total_row)
    return {
        "kind": "table",
        "headers": headers,
        "rows": rows,
        "widths": widths,
        "align": "center",
    }


def _unpaid_table(snapshot: dict[str, Any]) -> dict[str, Any]:
    dist = snapshot.get("distribution") or {}
    headers = ["序号", "案号", "申请执行人", "分配前剩余债权", "本次分配金额", "分配后剩余债权"]
    body: list[list[str]] = []
    for idx, line in enumerate(dist.get("lines") or [], start=1):
        body.append(
            [
                str(idx),
                str(line.get("case_no", "")),
                str(line.get("creditor", "")),
                fmt(line.get("remaining_before", "0")),
                fmt(line.get("total", "0")),
                fmt(line.get("remaining_after", "0")),
            ]
        )
    if body:
        body.append(
            [
                "合计", "", "",
                fmt(sum((D(r[3]) for r in body), D("0"))),
                fmt(sum((D(r[4]) for r in body), D("0"))),
                fmt(sum((D(r[5]) for r in body), D("0"))),
            ]
        )
    return {"kind": "table", "headers": headers, "rows": body,
            "widths": [0.8, 2.6, 2.0, 2.2, 2.2, 2.2], "align": "center"}


def _enhanced_sections(snapshot: dict[str, Any], court: str, debtor: str) -> list[dict[str, Any]]:
    """增强版方案正文：案件与债权审查 → 执行标的物及处置款 → 优先权审查 → 分配原则 →
    可分配金额 → 分配明细 → 未受偿情况。"""
    ctx = _snapshot_parts(snapshot, court, debtor)
    results, dist, req = ctx["results"], ctx["dist"], ctx["req"]
    name = ctx["debtor"]
    rows = detail_rows(snapshot, debtor)
    blocks: list[dict[str, Any]] = []

    # 一、案件基本情况与债权审查
    blocks.append({"kind": "head", "text": f"一、涉及{name}的案件基本情况与债权审查"})
    unique_cases = len({r["case_no"] for r in rows}) or len({r.get("case_no") for r in results})
    total_principal = sum((r["principal"] for r in rows), D("0"))
    total_outstanding = sum((D(r.get("total_outstanding", "0")) for r in results), D("0"))
    blocks.append(
        {
            "kind": "para",
            "text": (
                f"（一）本院执行的以{name}为被执行人的尚未执行完毕的案件共{unique_cases}件，"
                f"涉及债权{len(results)}笔，尚未清偿债务本金{fmt(total_principal)}元，"
                f"剩余债权合计{fmt(total_outstanding)}元。各案债权经核算审查如下："
            ),
        }
    )
    if results:
        blocks.append(_claim_review_table(snapshot))
    else:
        blocks.append({"kind": "para", "text": "（尚未录入债权）"})

    rec = dist.get("reconciliation") or {}
    funds = snapshot.get("funds") or []
    asset_gross = (
        D(rec.get("asset_gross", "0"))
        if rec
        else sum((D(a.get("gross_received", "0")) for a in (dist.get("asset_results") or [])), D("0"))
    )
    common_total = (
        D(rec.get("common_gross", "0"))
        if "common_gross" in rec
        else sum((D(f.get("amount", "0")) for f in funds if f.get("source_type") == "common"), D("0"))
    )
    unknown_total = (
        D(rec.get("unknown_source_amount", "0"))
        if rec
        else sum((D(f.get("amount", "0")) for f in funds if f.get("source_type") == "unknown"), D("0"))
    )
    gross_funds = D(rec.get("gross_funds", "0")) if rec else (asset_gross + common_total + unknown_total)
    blocks.append(
        {
            "kind": "para",
            "text": (
                f"（二）本次执行到位款项合计{fmt(gross_funds)}元，其中："
                f"执行标的物处置款{fmt(asset_gross)}元，普通到账款项{fmt(common_total)}元"
                + (f"，来源或归属尚未明确的款项{fmt(unknown_total)}元（暂不参与分配，待核实）" if unknown_total > 0 else "")
                + "。"
            ),
        }
    )
    fund_table = _fund_source_table(snapshot)
    if fund_table is not None:
        blocks.append(fund_table)

    # 二、执行标的物及处置情况
    blocks.append({"kind": "head", "text": "二、执行标的物及处置情况"})
    asset_results = dist.get("asset_results") or []
    if asset_results:
        blocks.append(
            {
                "kind": "para",
                "text": f"本次涉及执行标的物{len(asset_results)}项，分别计算处置款、处置费用、优先受偿及剩余款项，具体如下：",
            }
        )
        blocks.append(_asset_table(snapshot))
        for a in asset_results:
            blocks.append(
                {
                    "kind": "para",
                    "text": (
                        f"标的物「{a.get('asset_name', '')}」（归属被执行人{a.get('debtor', '') or '—'}）："
                        f"实际到账{fmt(a.get('gross_received', '0'))}元，扣除标的物处置费用{fmt(a.get('expense_total', '0'))}元，"
                        f"净处置款{fmt(a.get('net_proceeds', '0'))}元；优先受偿{fmt(a.get('priority_paid_total', '0'))}元，"
                        f"剩余款项{fmt(a.get('remainder', '0'))}元，"
                        f"{REMAINDER_DEST_LABELS.get(a.get('remainder_destination', 'none'), '')}。"
                    ),
                }
            )
    else:
        blocks.append(
            {
                "kind": "para",
                "text": "本次执行到位款项不涉及处置执行标的物，全部按资金来源明细分别核算。",
            }
        )

    # 三、优先权审查
    blocks.append({"kind": "head", "text": "三、优先权审查"})
    prio_table = _priority_table(snapshot)
    if prio_table is not None:
        blocks.append(
            {
                "kind": "para",
                "text": "同一标的物上的担保物权等优先权按顺位依次受偿，同一顺位不足清偿的按比例受偿；不同标的物上的优先权分别计算，不合并为同一顺位队列。具体如下：",
            }
        )
        blocks.append(prio_table)
    else:
        blocks.append({"kind": "para", "text": "经审查，本次执行的标的物上未登记优先权，或不涉及优先受偿。"})
    priority_total = (
        D(rec.get("priority_paid", "0"))
        if rec
        else sum((D(a.get("priority_paid_total", "0")) for a in asset_results), D("0"))
    )
    blocks.append({"kind": "para", "text": f"本次优先受偿合计{fmt(priority_total)}元。"})

    # 四、分配原则与可分配金额
    blocks.append({"kind": "head", "text": "四、分配原则及可分配金额"})
    if dist:
        mode = req.get("mode") or "proportional"
        if mode == "sequential":
            ordinary_rule = "对于普通债权，按照执行法院采取查封、扣押、冻结等执行措施的先后顺序依次受偿"
        elif mode == "custom":
            ordinary_rule = "普通债权按照经审查确认的自定义比例或金额方案进行分配"
        else:
            basis = req.get("basis") or "money_debt"
            if basis == "money_debt":
                ordinary_rule = (
                    "普通债权以各债权人尚未清偿的判决确定金钱债务（本金、一般债务利息及费用）为基数按比例分配；"
                    "金钱债务清偿完毕后仍有剩余的，再以各债权人剩余加倍部分债务利息为基数按比例分配"
                )
            elif basis == "principal":
                ordinary_rule = "普通债权以各债权人尚未清偿的本金为基数按比例分配"
            else:
                ordinary_rule = "普通债权以各债权人剩余债权总额为基数按比例分配"
        blocks.append(
            {
                "kind": "para",
                "text": (
                    "执行所得款先行扣除执行标的物处置费用及依法优先收取的执行费、诉讼费；"
                    "标的物剩余款项仅在经确认并入普通分配资金池后，方可用于普通债权分配；"
                    f"{ordinary_rule}。"
                ),
            }
        )
        asset_expenses = D(rec.get("asset_expenses", "0")) if rec else D("0")
        fee_deducted = D(rec.get("fee_deducted", "0")) if rec else D(req.get("fee_total", "0"))
        held_remainder = D(rec.get("held_remainder", "0")) if rec else D(dist.get("held_remainder", "0"))
        unattributed = D(rec.get("unattributed_total", "0")) if rec else D(dist.get("unattributed_total", "0"))
        extra_hold = ""
        if held_remainder > 0 or unattributed > 0 or unknown_total > 0:
            parts = []
            if held_remainder > 0:
                parts.append(f"暂不分配余额{fmt(held_remainder)}元")
            if unknown_total > 0:
                parts.append(f"来源不明款项{fmt(unknown_total)}元")
            if unattributed > 0:
                parts.append(f"归属未定滞留款{fmt(unattributed)}元")
            extra_hold = "；另有" + "、".join(parts)
        reserved_total = D(dist.get("reserved_total", rec.get("reserved_total", "0")))
        reserved_note = ""
        if reserved_total > 0:
            disbursed_total = D(dist.get("disbursed_total", rec.get("disbursed_total", str(D(dist.get("allocated_total", "0")) - reserved_total))))
            reserved_note = (
                f"；其中本次实际发放合计{fmt(disbursed_total)}元，"
                f"预留份额合计{fmt(reserved_total)}元（标记为「预留」，不列为本次发放）"
            )
        blocks.append(
            {
                "kind": "para",
                "text": (
                    f"本次扣除标的物处置费用{fmt(asset_expenses)}元、执行费及诉讼费{fmt(fee_deducted)}元；"
                    f"可分配金额合计{fmt(dist.get('distributable', '0'))}元（含优先受偿{fmt(priority_total)}元），"
                    f"已分配合计{fmt(dist.get('allocated_total', '0'))}元，未分配余额{fmt(dist.get('unallocated', '0'))}元"
                    f"{reserved_note}{extra_hold}。"
                ),
            }
        )
    else:
        blocks.append({"kind": "para", "text": "（待生成分配结果后填写）"})

    # 五、分配明细
    blocks.append({"kind": "head", "text": f"五、涉被执行人{name}执行款分配明细表"})
    blocks.append(_detail_table(rows))

    # 六、未受偿情况
    blocks.append({"kind": "head", "text": "六、未受偿情况"})
    if dist:
        blocks.append(
            {
                "kind": "para",
                "text": "本次分配后，各债权人尚未受偿的债权金额如下（分配后剩余债权仍可依法继续执行）：",
            }
        )
        blocks.append(_unpaid_table(snapshot))
    else:
        blocks.append({"kind": "para", "text": "（待生成分配结果后填写）"})
    return blocks


def _objection_notice_text(court: str) -> str:
    """规范的异议权利告知（明确区分签收与无异议，保留法定十五日异议权）。"""
    court_name = court or "本院"
    return (
        f"注：如对分配方案有异议，请于收到本方案之日起{legal_texts.OBJECTION_DAYS}日内向"
        f"{court_name}书面提出；如无异议，请签名确认（详见另附《分配方案送达及意见确认书》）。"
        "签收本分配方案仅表示已收到该文书，不视为同意分配方案内容，亦不视为放弃法定异议权。"
    )


def _enhanced_tail(snapshot: dict[str, Any], ctx: dict[str, Any], *, audience: str = "party") -> list[dict[str, Any]]:
    """增强版方案尾部：法律依据、异议权利告知、法院落款；内部版另附复核留痕。"""
    blocks: list[dict[str, Any]] = []
    mode = ctx["req"].get("mode") or "proportional"
    blocks.append({"kind": "head", "text": "七、分配法律依据"})
    for item in legal_texts.articles_for_mode(mode):
        blocks.append({"kind": "small", "text": legal_texts.format_article(item)})
    blocks.append({"kind": "para", "text": _objection_notice_text(ctx["court"])})
    blocks.append({"kind": "right", "text": ctx["court"] or "人民法院"})
    blocks.append({"kind": "right", "text": _doc_date(snapshot, ctx["meta"])})
    if audience == "internal":
        blocks.extend(_review_notes_blocks(snapshot, ctx))
    return blocks


def _review_notes_blocks(snapshot: dict[str, Any], ctx: dict[str, Any]) -> list[dict[str, Any]]:
    """内部留痕：复核与确认情况说明（快照编号、哈希指纹、版本、计算摘要、复核人与操作记录）。"""
    blocks: list[dict[str, Any]] = [{"kind": "small_head", "text": "附：内部核算留痕与复核确认说明（仅供内部归档）"}]
    mode = ctx["req"].get("mode") or "proportional"
    review = snapshot.get("review") or {}
    meta = ctx["meta"] or {}
    signoff = meta.get("review_signoff") or {}
    key_facts = snapshot.get("key_facts") or {}
    fact_text = "；".join(
        f"{KEY_FACT_LABELS.get(k, k)}：{'是' if v is True else ('否' if v is False else '未核实')}"
        for k, v in key_facts.items()
    )
    confirmations = snapshot.get("confirmations") or {}
    confirmed_count = sum(len(v) for v in confirmations.values())
    assets = snapshot.get("assets") or []
    verified_assets = sum(1 for a in assets if a.get("verified"))
    verified_prio = sum(
        1
        for c in snapshot.get("cases") or []
        for cl in c.get("claims") or []
        if (cl.get("priority") or {}).get("type") not in (None, "", "none") and (cl.get("priority") or {}).get("verified")
    )
    app_ver = snapshot.get("app_version", "")
    ver_suffix = f"，程序版本 {app_ver}" if app_ver else ""
    notes = [
        f"1. 本材料依据核算快照 {snapshot.get('snapshot_id', '')} 生成，核算截止日 {snapshot.get('cutoff', '')}，"
        f"引擎版本 {snapshot.get('engine_version', '')}，规则版本 {snapshot.get('rules_version', '')}{ver_suffix}。",
        f"2. 快照指纹 {snapshot.get('payload_hash', '')}，可据此校验方案所载数据未被改动。",
        f"3. 复核结论：{review.get('summary', '未复核')}；"
        + ("不存在阻断项，可生成正式文书。" if review.get("formal_ready") else "存在阻断项，不得作为正式分配方案，仅可作为草稿／待复核材料。"),
        f"4. 关键法律事实：{fact_text or '未记录'}。",
        f"5. 适用规则确认事项共确认 {confirmed_count} 项；标的物核对 {verified_assets}/{len(assets)} 项；优先权核对 {verified_prio} 项。",
        (
            f"6. 人工复核：复核人 {signoff.get('actor', '')}，复核时间 {signoff.get('at', '')}，"
            f"复核说明：{signoff.get('note', '') or '无'}。"
            if signoff.get("actor")
            else "6. 人工复核：未记录复核人、复核时间与复核说明（不得作为正式分配方案）。"
        ),
        "7. 本方案所载法律规则仅为提示，是否适用及最终分配结果由承办人审查确认。",
    ]
    for note in notes:
        blocks.append({"kind": "small", "text": note})
    pending = legal_texts.unverified(mode)
    if pending:
        blocks.append(
            {
                "kind": "small",
                "text": f"8. 以下条文原文未内置，出具前请核对现行有效文本：{'；'.join(pending)}。",
            }
        )
    return blocks


def build_plan_blocks(
    snapshot: dict[str, Any],
    *,
    court: str = "",
    debtor: str = "",
    audience: str = "party",
) -> list[dict[str, Any]]:
    """《执行财产分配方案》全文内容块。

    audience="party"（默认）：当事人正式送达版，仅展示规范法院文书内容，不附内部版本、快照指纹及复核日志；
    audience="internal"：内部留痕版，附带快照编号、哈希、规则确认与复核记录。
    """
    ctx = _snapshot_parts(snapshot, court, debtor)
    meta = ctx["meta"]
    blocks: list[dict[str, Any]] = [
        {"kind": "court", "text": ctx["court"] or "人民法院"},
        {"kind": "title", "text": "执行财产分配方案"},
    ]
    if snapshot.get("draft"):
        # 草稿标记必须紧跟在标题后，避免未核实的材料被当作正式方案使用
        blocks.append(
            {
                "kind": "draft_banner",
                "text": "【草稿／待复核】关键法律事实或必要事项尚未核实，本材料不得作为正式分配方案送达",
            }
        )
    if _is_enhanced(snapshot):
        blocks.extend(_enhanced_sections(snapshot, court, debtor))
        blocks.extend(_enhanced_tail(snapshot, ctx, audience=audience))
        return blocks
    blocks.extend(_sections(snapshot, court, debtor))

    # 五、分配法律依据
    mode = ctx["req"].get("mode") or "proportional"
    blocks.append({"kind": "head", "text": "五、分配法律依据"})
    for item in legal_texts.articles_for_mode(mode):
        blocks.append({"kind": "small", "text": legal_texts.format_article(item)})
    blocks.append({"kind": "para", "text": _objection_notice_text(ctx["court"])})
    blocks.append({"kind": "right", "text": ctx["court"] or "人民法院"})
    blocks.append({"kind": "right", "text": _doc_date(snapshot, meta)})

    if audience == "internal":
        blocks.extend(_review_notes_blocks(snapshot, ctx))
    return blocks


def receipt_parties(snapshot: dict[str, Any], debtor: str = "") -> list[dict[str, Any]]:
    """从同一份快照提取需分别出具《分配方案送达及意见确认书》的当事人列表（申请执行人 + 被执行人）。"""
    ctx = _snapshot_parts(snapshot, "", debtor)
    rows = detail_rows(snapshot, debtor)
    dist = ctx["dist"] or {}
    rec = dist.get("reconciliation") or {}
    gross = D(rec.get("gross_funds", "0")) if dist.get("asset_mode") and rec else D(ctx["req"].get("amount", "0"))
    distributable = D(dist.get("distributable", "0")) if dist else D("0")

    parties: list[dict[str, Any]] = []
    # 1) 按申请执行人汇总（保留首次出现顺序；若同一申请执行人涉及多个执行案号，合并列明全部案号与拟分配总额）
    cred_order: list[str] = []
    cred_map: dict[str, dict[str, Any]] = {}
    all_case_nos: list[str] = []
    for row in rows:
        case_no = str(row.get("case_no") or "").strip()
        if case_no and case_no not in all_case_nos:
            all_case_nos.append(case_no)
        cname = str(row.get("creditor") or "").strip() or "申请执行人"
        if cname not in cred_map:
            cred_order.append(cname)
            cred_map[cname] = {
                "name": cname,
                "role": "申请执行人",
                "case_nos": [],
                "amount": D("0"),
                "disbursed": D("0"),
                "reserved": D("0"),
            }
        entry = cred_map[cname]
        if case_no and case_no not in entry["case_nos"]:
            entry["case_nos"].append(case_no)
        entry["amount"] += D(row.get("amount", "0"))
        entry["disbursed"] += D(row.get("disbursed_amount", row.get("amount", "0")))
        entry["reserved"] += D(row.get("reserved_amount", "0"))

    for cname in cred_order:
        entry = cred_map[cname]
        if entry["reserved"] > 0:
            amount_desc = (
                f"拟分配受偿 {fmt(entry['amount'])} 元"
                f"（其中本次发放 {fmt(entry['disbursed'])} 元，预留 {fmt(entry['reserved'])} 元）"
            )
        else:
            amount_desc = f"本次拟分配受偿 {fmt(entry['amount'])} 元"
        parties.append(
            {
                "name": entry["name"],
                "role": entry["role"],
                "case_nos": "、".join(entry["case_nos"]) or "—",
                "amount_desc": amount_desc,
            }
        )

    # 2) 按被执行人分别生成（支持多被执行人）
    debtor_names: list[str] = []
    for c in ctx["cases"]:
        dname = str(c.get("debtor") or "").strip()
        if dname and dname not in debtor_names:
            debtor_names.append(dname)
    if not debtor_names:
        fallback_d = ctx["debtor"] or "被执行人"
        debtor_names.append(fallback_d)

    for dname in debtor_names:
        d_cases = [
            str(c.get("case_no") or "").strip()
            for c in ctx["cases"]
            if (str(c.get("debtor") or "").strip() == dname or len(debtor_names) == 1)
            and str(c.get("case_no") or "").strip()
        ]
        unique_d_cases: list[str] = []
        for cn in d_cases or all_case_nos:
            if cn not in unique_d_cases:
                unique_d_cases.append(cn)
        parties.append(
            {
                "name": dname,
                "role": "被执行人",
                "case_nos": "、".join(unique_d_cases) or "—",
                "amount_desc": f"本次执行到位资金合计 {fmt(gross)} 元，扣除相关费用后可分配金额 {fmt(distributable)} 元",
            }
        )
    return parties


def build_receipt_blocks(snapshot: dict[str, Any], *, court: str = "", debtor: str = "") -> list[dict[str, Any]]:
    """《分配方案送达及意见确认书》全文内容块（按当事人分生成，每位当事人独立成页）。

    仅包含当事人正式送达与签字确认内容，严禁出现程序版本、快照哈希等内部技术信息；
    明确区分「签收送达」与「无异议确认」，不得将签收解释为放弃法定异议权。
    """
    ctx = _snapshot_parts(snapshot, court, debtor)
    court_name = ctx["court"] or "人民法院"
    debtor_name = ctx["debtor"] or "被执行人"
    cutoff = snapshot.get("cutoff", "") or _doc_date(snapshot, ctx["meta"])
    is_draft = bool(snapshot.get("draft"))
    parties = receipt_parties(snapshot, debtor)
    blocks: list[dict[str, Any]] = []

    for idx, party in enumerate(parties):
        if idx > 0:
            blocks.append({"kind": "page_break"})
        blocks.append({"kind": "court", "text": court_name})
        blocks.append({"kind": "title", "text": "分配方案送达及意见确认书"})
        if is_draft:
            blocks.append(
                {
                    "kind": "draft_banner",
                    "text": "【草稿／待复核】本材料仅供内部审核，不得向当事人正式送达",
                }
            )

        blocks.append(
            {
                "kind": "table",
                "headers": ["当事人及案件信息", "具体内容"],
                "widths": [4.6, 11.4],
                "rows": [
                    ["当事人名称", party["name"]],
                    ["诉讼地位", party["role"]],
                    ["执行案号", party["case_nos"]],
                    ["送达文书名称", f"涉被执行人{debtor_name}《执行财产分配方案》（核算截止日：{cutoff}）"],
                    ["本次涉及金额", party["amount_desc"]],
                ],
            }
        )

        blocks.append({"kind": "head", "text": "一、收到分配方案签收确认"})
        blocks.append(
            {
                "kind": "para",
                "text": (
                    f"本人（本单位）已收到{court_name}送达的涉被执行人{debtor_name}"
                    "《执行财产分配方案》一份（共 ____ 页），特此确认签收。"
                ),
            }
        )
        blocks.append(
            {
                "kind": "notice",
                "text": (
                    "【特别告知：签收与异议权的区分】签收本分配方案仅证明您已收到该文书，"
                    "不代表您同意分配方案的内容，亦不得解释为放弃法定异议权。"
                    f"如对分配方案有异议，您有权自收到本方案之日起{legal_texts.OBJECTION_DAYS}日内"
                    f"向{court_name}提出书面异议。"
                ),
            }
        )

        blocks.append({"kind": "head", "text": "二、对分配方案的意见选择（请勾选一项，也可仅签收后在十五日内书面反馈）"})
        blocks.append(
            {
                "kind": "table",
                "headers": ["意见选择", "说明"],
                "widths": [4.8, 11.2],
                "rows": [
                    [
                        "☐  仅确认签收（暂不表态）",
                        f"已收到分配方案，保留自收到之日起{legal_texts.OBJECTION_DAYS}日内提出书面异议的法定权利。",
                    ],
                    [
                        "☐  无异议",
                        "已核对分配方案所载金额、分配顺序及受偿数额，无异议，同意按该分配方案执行。",
                    ],
                    [
                        "☐  有异议",
                        "对分配方案存在异议，具体异议内容及理由详见下方异议填写区域（或另附书面异议材料）。",
                    ],
                ],
            }
        )

        blocks.append({"kind": "head", "text": "三、异议内容填写区域（勾选「有异议」时填写，篇幅不足可另附页）"})
        blocks.append(
            {
                "kind": "table",
                "headers": ["异议事项、具体理由及事实法律依据"],
                "widths": [16.0],
                "rows": [
                    ["\n\n\n\n\n\n"],
                ],
            }
        )

        blocks.append({"kind": "head", "text": "四、当事人或委托代理人签字、盖章及联系方式"})
        blocks.append(
            {
                "kind": "table",
                "headers": ["栏目", "填写内容", "栏目", "填写内容"],
                "widths": [3.6, 4.4, 3.6, 4.4],
                "rows": [
                    ["当事人签名 / 盖章", " ", "签收日期", "      年    月    日"],
                    ["委托代理人签名", " ", "代理权限", "☐ 一般代理  ☐ 特别授权"],
                    ["联系电话", " ", "证件号 / 统一代码", " "],
                    ["送达地址", " ", "备注", " "],
                ],
            }
        )
        blocks.append(
            {
                "kind": "small",
                "text": (
                    f"说明：本确认书由各当事人分别填写并签章；未在收到分配方案之日起{legal_texts.OBJECTION_DAYS}日内"
                    "提出书面异议的，人民法院将依法按照分配方案进行分配。"
                ),
            }
        )
    return blocks


def build_minutes_blocks(snapshot: dict[str, Any], *, court: str = "", debtor: str = "") -> list[dict[str, Any]]:
    """《合议庭评议笔录（内部存档版）》全文内容块（保留快照编号、哈希、计算过程、复核人与操作记录）。"""
    ctx = _snapshot_parts(snapshot, court, debtor)
    meta = ctx["meta"]
    name = ctx["debtor"]
    handler = meta.get("panel_handler") or "承办人"
    clerk = meta.get("panel_clerk") or "记录人"
    members = meta.get("panel_members") or "合议庭成员"
    day = _doc_date(snapshot, meta)
    blocks: list[dict[str, Any]] = [
        {"kind": "title", "text": "合议庭评议笔录（内部存档）"},
    ]
    if snapshot.get("draft"):
        blocks.append(
            {
                "kind": "draft_banner",
                "text": "【草稿／待复核】关键法律事实或必要事项尚未核实，仅供内部研究参考",
            }
        )
    blocks.extend(
        [
            {"kind": "para", "text": f"评议时间：{day}{meta.get('panel_time', '')}"},
            {"kind": "para", "text": f"评议地点：{meta.get('panel_place', '') or '本院执行局合议室'}"},
            {"kind": "para", "text": f"参加人：{members}"},
            {"kind": "para", "text": f"承办人：{handler}    记录人：{clerk}"},
            {"kind": "para", "text": "评议记录如下："},
            {
                "kind": "para",
                "text": f"{handler}：现在合议庭对涉及被执行人{name}的执行款分配事项进行合议，先由案件承办人汇报案件情况。",
            },
        ]
    )
    for block in (_enhanced_sections(snapshot, court, debtor) if _is_enhanced(snapshot) else _sections(snapshot, court, debtor)):
        if block["kind"] == "para":
            blocks.append({"kind": "para", "text": f"{handler}：{block['text']}"})
        elif block["kind"] == "table":
            blocks.append(block)
        else:
            blocks.append(block)

    blocks.append({"kind": "para", "text": "请合议庭评议？"})
    mode = ctx["req"].get("mode") or "proportional"
    if ctx["dist"]:
        basis_text = f"执行所得款优先扣除执行费、诉讼费，{_principle_clause(ctx['dist'], ctx['req'])}"
    else:
        basis_text = "本次仅对各案债权金额进行核算确认"
    blocks.append(
        {
            "kind": "para",
            "text": f"{members}：听取了汇报，我同意承办人的意见，{basis_text}。我同意该分配方案。",
        }
    )
    blocks.append({"kind": "para", "text": f"{handler}：合议庭有无新的评议意见？"})
    blocks.append({"kind": "para", "text": f"{members}：没有了。"})
    blocks.append(
        {
            "kind": "para",
            "text": (
                f"{handler}：经合议庭评议，形成一致意见：依照{legal_texts.citation_chain(mode)}，"
                f"对被执行人{name}执行到位款项进行分配，明细表如下："
            ),
        }
    )
    blocks.append(_detail_table(detail_rows(snapshot, debtor)))
    blocks.append({"kind": "para", "text": "以上笔录经核对无误。"})
    blocks.append({"kind": "right", "text": f"合议庭成员签名：{members}"})
    blocks.append({"kind": "right", "text": f"记录人签名：{clerk}"})
    blocks.append({"kind": "right", "text": day})
    # 内部版保留完整核算留痕（快照编号、SHA-256 哈希、版本、复核人与规则确认记录）
    blocks.extend(_review_notes_blocks(snapshot, ctx))
    return blocks


def render_blocks_preview_text(blocks: list[dict[str, Any]]) -> str:
    """将文书内容块转换为适合手机应用内离线预览的清晰纯文本。"""
    lines: list[str] = []
    page_no = 1
    for block in blocks:
        kind = block.get("kind")
        if kind == "page_break":
            page_no += 1
            lines.append("")
            lines.append(f"══════════ 第 {page_no} 份 / 分页 ══════════")
            lines.append("")
            continue
        if kind == "table":
            headers = [str(h) for h in (block.get("headers") or [])]
            rows = block.get("rows") or []
            if headers:
                lines.append("【表格】" + " ｜ ".join(headers))
                lines.append("─" * 34)
            for row in rows:
                cells = [str(c).strip() or "（空）" for c in row]
                lines.append(" ｜ ".join(cells))
            lines.append("─" * 34)
            continue
        text = str(block.get("text", "")).strip()
        if not text:
            continue
        if kind == "court":
            lines.append(f"【{text}】")
        elif kind == "title":
            lines.append(f"《{text}》")
            lines.append("")
        elif kind == "draft_banner":
            lines.append(f"!!! {text} !!!")
            lines.append("")
        elif kind in ("head", "small_head"):
            lines.append("")
            lines.append(text)
        elif kind == "notice":
            lines.append(f"※ {text}")
        elif kind == "right":
            lines.append(f"        {text}")
        else:
            lines.append(f"  {text}")
    return "\n".join(lines).strip()

