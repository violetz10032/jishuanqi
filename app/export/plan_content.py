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
    """分配明细表的数据行：一案一行。"""
    ctx = _snapshot_parts(snapshot, "", debtor)
    results, cases, dist, req = ctx["results"], ctx["cases"], ctx["dist"], ctx["req"]
    fee_case = req.get("fee_case_no") or ""
    case_by_no = {c.get("case_no"): c for c in cases}
    paid = {line["claim_id"]: D(line["total"]) for line in dist.get("lines") or []}

    rows: list[dict[str, Any]] = []
    for index, r in enumerate(results, start=1):
        case = case_by_no.get(r["case_no"], {})
        case_cost = sum((D(cl.get("court_costs", "0")) for cl in case.get("claims") or []), D("0"))
        case_fee = D(case.get("execution_fee", "0"))
        if fee_case and r["case_no"] == fee_case:
            # 参考文稿中执行费、受理费只在扣划来源案件项下收取
            case_cost = max(case_cost, D(req.get("court_costs", "0")))
            case_fee = max(case_fee, D(req.get("execution_fee", "0")))
        rows.append(
            {
                "no": index,
                "case_no": r["case_no"],
                "creditor": r["creditor"],
                "debtor": case.get("debtor") or ctx["debtor"],
                "principal": D(r["outstanding_principal"]),
                "court_costs": case_cost,
                "execution_fee": case_fee,
                "amount": paid.get(r["claim_id"], D("0")),
            }
        )
    return rows


def _money_or_blank(value: Any) -> str:
    """金额为 0 时留空，与实务表格的填写习惯一致。"""
    amount = D(value)
    return "" if amount == 0 else fmt(amount)


def _detail_table(rows: list[dict[str, Any]]) -> dict[str, Any]:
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
            "widths": [1.0, 3.4, 1.7, 2.5, 2.3, 1.6, 1.6, 2.0], "align": "center"}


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
    blocks.append(
        {
            "kind": "para",
            "text": (
                f"（一）本院执行的以{name}为被执行人的尚未执行完毕的案件共{len(rows)}件，"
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
        basis_text = (
            "以申请执行案件尚未清偿的本金为基数按比例分配"
            if req.get("basis") == "principal"
            else "以各债权人尚未清偿的债权总额为基数按比例分配"
        )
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
        ratio = dist.get("settle_ratio_percent", "")
        fee_case = req.get("fee_case_no") or ""
        lead = f"{fee_case}执行案件" if fee_case else "本案执行所得款"
        sentence = (
            f"{lead}被执行人应承担的执行费{fmt(req.get('execution_fee', '0'))}元、"
            f"案件受理费{fmt(req.get('court_costs', '0'))}元，此次分配中优先收取，"
            f"合计{fmt(fee_total)}元。剩余可分配金额为：{fmt(distributable)}元。"
        )
        if ratio:
            sentence += (
                f"参与分配基数合计为：{fmt(basis_total)}元。"
                f"清偿率为{fmt(distributable)}÷{fmt(basis_total)}≈{ratio}。"
            )
        blocks.append({"kind": "para", "text": sentence})
    else:
        blocks.append({"kind": "para", "text": "（待生成分配结果后填写）"})

    # 四、分配明细表
    blocks.append({"kind": "head", "text": f"四、涉被执行人{name}执行款分配明细表"})
    blocks.append(_detail_table(rows))
    return blocks


def build_plan_blocks(snapshot: dict[str, Any], *, court: str = "", debtor: str = "") -> list[dict[str, Any]]:
    """《执行财产分配方案》全文内容块。"""
    ctx = _snapshot_parts(snapshot, court, debtor)
    meta = ctx["meta"]
    blocks: list[dict[str, Any]] = [
        {"kind": "court", "text": ctx["court"] or "人民法院"},
        {"kind": "title", "text": "执行财产分配方案"},
    ]
    blocks.extend(_sections(snapshot, court, debtor))

    # 五、分配法律依据
    blocks.append({"kind": "head", "text": "五、分配法律依据"})
    for item in legal_texts.ARTICLES:
        blocks.append({"kind": "small", "text": legal_texts.format_article(item)})
    blocks.append(
        {
            "kind": "para",
            "text": (
                f"注：如对分配方案有异议，请于{legal_texts.OBJECTION_DAYS}日内向"
                f"{ctx['court'] or '本院'}书面提出，如无异议，请签名。"
            ),
        }
    )
    blocks.append({"kind": "right", "text": ctx["court"] or "人民法院"})
    blocks.append({"kind": "right", "text": _doc_date(snapshot, meta)})

    # 附：核算说明（保留可追溯信息）
    blocks.append({"kind": "small_head", "text": "附：核算与复核说明"})
    review = snapshot.get("review") or {}
    notes = [
        f"1. 本方案依据核算快照 {snapshot.get('snapshot_id', '')} 生成，"
        f"核算截止日 {snapshot.get('cutoff', '')}，引擎版本 {snapshot.get('engine_version', '')}，"
        f"规则版本 {snapshot.get('rules_version', '')}。",
        f"2. 快照指纹 {snapshot.get('payload_hash', '')}，可据此校验方案所载数据未被改动。",
        f"3. 复核结论：{review.get('summary', '未复核')}。",
        "4. 本方案所载法律规则仅为提示，是否适用及最终分配结果由承办人审查确认。",
    ]
    for note in notes:
        blocks.append({"kind": "small", "text": note})
    pending = legal_texts.unverified()
    if pending:
        blocks.append(
            {
                "kind": "small",
                "text": f"5. 以下条文原文未内置，出具前请核对现行有效文本：{'；'.join(pending)}。",
            }
        )
    return blocks


def build_minutes_blocks(snapshot: dict[str, Any], *, court: str = "", debtor: str = "") -> list[dict[str, Any]]:
    """《合议庭评议笔录》全文内容块。"""
    ctx = _snapshot_parts(snapshot, court, debtor)
    meta = ctx["meta"]
    name = ctx["debtor"]
    handler = meta.get("panel_handler") or "承办人"
    clerk = meta.get("panel_clerk") or "记录人"
    members = meta.get("panel_members") or "合议庭成员"
    day = _doc_date(snapshot, meta)
    blocks: list[dict[str, Any]] = [
        {"kind": "title", "text": "合议庭评议笔录"},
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
    for block in _sections(snapshot, court, debtor):
        if block["kind"] == "para":
            blocks.append({"kind": "para", "text": f"{handler}：{block['text']}"})
        elif block["kind"] == "table":
            blocks.append(block)
        else:
            blocks.append(block)

    blocks.append({"kind": "para", "text": "请合议庭评议？"})
    basis_text = (
        "执行所得款优先扣除执行费、诉讼费，以申请执行案件尚未清偿的本金为基数按比例分配"
        if ctx["req"].get("basis") == "principal"
        else "执行所得款优先扣除执行费、诉讼费，以尚未清偿的债权总额为基数按比例分配"
    )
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
                f"{handler}：经合议庭评议，形成一致意见：依照{legal_texts.citation_chain()}，"
                f"对被执行人{name}执行到位款项进行分配，明细表如下："
            ),
        }
    )
    blocks.append(_detail_table(detail_rows(snapshot, debtor)))
    blocks.append({"kind": "para", "text": "以上笔录经核对无误。"})
    blocks.append({"kind": "right", "text": f"合议庭成员签名：{members}"})
    blocks.append({"kind": "right", "text": f"记录人签名：{clerk}"})
    blocks.append({"kind": "right", "text": day})
    return blocks
