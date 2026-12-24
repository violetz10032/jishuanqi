"""结果复核。

复核项与任务书模块 5 对应：
1. 分配金额是否超过可分配金额
2. 各案件债权金额是否正确（内部勾稽）
3. 是否存在重复计算
4. 是否遗漏优先权
5. 是否存在未核实事项（规则未确认、参数缺省）
6. 分配金额合计是否一致
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .distribution import MODE_PROPORTIONAL, DistributionResult
from .facts import FACT_BY_KEY
from .models import (
    PRIORITY_REVIEW_CONFIRMED,
    PRIORITY_REVIEW_REJECTED,
)
from .money import ZERO, q2
from .settlement import ClaimResult

LEVEL_ERROR = "error"
LEVEL_WARNING = "warning"
LEVEL_INFO = "info"

# 三级复核含义：
# 错误 = 阻断项，未解决不得生成正式方案（仅可出内部草稿）；
# 警告 = 须披露项，允许继续，但必须在方案中写明；
# 提示 = 保留审查记录，不影响导出。
LEVEL_LABELS = {
    LEVEL_ERROR: "阻断",
    LEVEL_WARNING: "须披露",
    LEVEL_INFO: "提示",
}


@dataclass
class CheckItem:
    code: str
    level: str
    title: str
    detail: str = ""
    subject: str = ""

    @property
    def level_label(self) -> str:
        return LEVEL_LABELS.get(self.level, self.level)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "level": self.level,
            "level_label": self.level_label,
            "title": self.title,
            "detail": self.detail,
            "subject": self.subject,
        }


@dataclass
class ReviewReport:
    items: list[CheckItem] = field(default_factory=list)

    def add(self, code: str, level: str, title: str, detail: str = "", subject: str = "") -> None:
        self.items.append(CheckItem(code, level, title, detail, subject))

    @property
    def errors(self) -> list[CheckItem]:
        return [i for i in self.items if i.level == LEVEL_ERROR]

    @property
    def warnings(self) -> list[CheckItem]:
        return [i for i in self.items if i.level == LEVEL_WARNING]

    @property
    def infos(self) -> list[CheckItem]:
        return [i for i in self.items if i.level == LEVEL_INFO]

    @property
    def passed(self) -> bool:
        return not self.errors

    @property
    def blocking(self) -> list[CheckItem]:
        """阻断项：存在即不得生成正式方案。"""
        return self.errors

    @property
    def disclosable(self) -> list[CheckItem]:
        """须披露项：正式方案中必须写明。"""
        return self.warnings

    def summary(self) -> str:
        return f"阻断 {len(self.errors)} 项，须披露 {len(self.warnings)} 项，提示 {len(self.infos)} 项"

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [i.to_dict() for i in self.items],
            "summary": self.summary(),
            "passed": self.passed,
            "blocking_count": len(self.blocking),
            "disclosable_count": len(self.disclosable),
        }


def run_review(
    results: list[ClaimResult],
    distribution: DistributionResult | None = None,
    rule_evaluations: list | None = None,
    params: dict[str, Any] | None = None,
    fact_records: list | None = None,
    assets: list | None = None,
) -> ReviewReport:
    report = ReviewReport()
    params = params or {}
    assets = list(assets or [])
    asset_by_id = {a.asset_id: a for a in assets}

    # ---- 1. 债权金额内部勾稽 ----
    for r in results:
        expected_total = q2(r.principal_in + r.court_costs_in + r.general_interest + r.double_interest)
        if expected_total != q2(r.total_claim):
            report.add(
                "CLAIM_TOTAL_MISMATCH",
                LEVEL_ERROR,
                "债权总额勾稽不一致",
                f"本金+费用+一般利息+加倍利息={expected_total}，记录总额={r.total_claim}",
                f"{r.case_no} / {r.creditor}",
            )
        expected_out = q2(r.total_claim - (r.total_paid - _unapplied(r)))
        if expected_out != r.total_outstanding:
            report.add(
                "CLAIM_BALANCE_MISMATCH",
                LEVEL_ERROR,
                "债权余额勾稽不一致",
                f"应有余额 {expected_out}，实际余额 {r.total_outstanding}",
                f"{r.case_no} / {r.creditor}",
            )
        if r.total_outstanding < ZERO:
            report.add(
                "NEGATIVE_BALANCE",
                LEVEL_ERROR,
                "剩余债权为负数",
                f"剩余债权 {r.total_outstanding}",
                f"{r.case_no} / {r.creditor}",
            )
        for w in r.warnings:
            report.add("ENGINE_WARNING", LEVEL_WARNING, "核算提示", w, f"{r.case_no} / {r.creditor}")

    # ---- 2. 重复计算 ----
    seen_ids: dict[str, int] = {}
    for r in results:
        seen_ids[r.claim_id] = seen_ids.get(r.claim_id, 0) + 1
    for claim_id, count in seen_ids.items():
        if count > 1:
            report.add("DUPLICATE_CLAIM", LEVEL_ERROR, "债权编号重复", f"编号 {claim_id} 出现 {count} 次")

    for r in results:
        combos: dict[tuple, int] = {}
        for app in r.applications:
            key = (app.date.isoformat(), str(app.amount), app.kind)
            combos[key] = combos.get(key, 0) + 1
        for key, count in combos.items():
            if count > 1:
                report.add(
                    "DUPLICATE_PAYMENT",
                    LEVEL_WARNING,
                    "疑似重复清偿记录",
                    f"同一日期、同一金额、同一类型的清偿出现 {count} 次：{key[0]} / {key[1]} / {key[2]}",
                    f"{r.case_no} / {r.creditor}",
                )

    # ---- 3. 优先权遗漏 ----
    has_priority = any(r.is_priority for r in results)
    if has_priority and distribution is not None and not distribution.request.settle_priority_first:
        report.add(
            "PRIORITY_NOT_SETTLED",
            LEVEL_ERROR,
            "存在优先债权但未先行处理",
            "已录入优先权债权，但本次分配未启用“优先债权先行”",
        )
    for r in results:
        if r.is_priority and r.secured_amount is None:
            report.add(
                "PRIORITY_NO_CAP",
                LEVEL_WARNING,
                "优先受偿限额未填写",
                f"优先权类型 {r.priority_type}，未填写优先受偿限额，已按全部剩余债权处理",
                f"{r.case_no} / {r.creditor}",
            )
        if r.is_priority and r.secured_amount is not None and r.secured_amount > r.total_outstanding:
            report.add(
                "PRIORITY_CAP_OVER",
                LEVEL_INFO,
                "优先受偿限额高于剩余债权",
                f"限额 {r.secured_amount}，剩余债权 {r.total_outstanding}，按剩余债权处理",
                f"{r.case_no} / {r.creditor}",
            )

    # ---- 3-1. 优先权与执行标的物的对应关系（不同财产的优先权不得跨物混排） ----
    for r in results:
        if not r.is_priority:
            continue
        asset = asset_by_id.get(r.asset_id)
        if assets and not r.asset_id:
            report.add(
                "PRIORITY_NO_ASSET",
                LEVEL_ERROR,
                "优先权未关联执行标的物",
                f"优先权类型 {r.priority_type}，未指明对应的执行标的物，"
                "无法确定其可优先受偿的财产范围，不得据此自动排列顺位。",
                f"{r.case_no} / {r.creditor}",
            )
        elif r.asset_id and assets and asset is None:
            report.add(
                "PRIORITY_ASSET_UNKNOWN",
                LEVEL_ERROR,
                "优先权指向的标的物不存在",
                f"标的物编号 {r.asset_id} 未在本案标的物清单中登记，请先补录标的物。",
                f"{r.case_no} / {r.creditor}",
            )
        if asset is not None:
            if asset.disposal_amount is None:
                report.add(
                    "ASSET_NO_DISPOSAL",
                    LEVEL_WARNING,
                    "标的物未填写处置变价款",
                    f"标的物“{asset.asset_name}”未填写处置金额，无法限定优先受偿的财产范围，请补充。",
                    asset.asset_name,
                )
            elif r.secured_amount is not None and r.secured_amount > asset.disposal_amount:
                report.add(
                    "PRIORITY_OVER_ASSET",
                    LEVEL_WARNING,
                    "优先受偿限额高于标的物变价款",
                    f"限额 {r.secured_amount} 元，标的物“{asset.asset_name}”变价 {asset.disposal_amount} 元，"
                    "超出部分不得就本标的物优先受偿。",
                    f"{r.case_no} / {r.creditor}",
                )
        if r.priority_review_status == PRIORITY_REVIEW_REJECTED:
            report.add(
                "PRIORITY_REVIEW_REJECTED",
                LEVEL_ERROR,
                "优先权已核实不成立但仍参与优先受偿",
                f"优先权类型 {r.priority_type} 的审查状态为“核实不成立”，请更正优先权信息后重新核算。",
                f"{r.case_no} / {r.creditor}",
            )
        elif r.priority_review_status != PRIORITY_REVIEW_CONFIRMED:
            report.add(
                "PRIORITY_REVIEW_PENDING",
                LEVEL_WARNING,
                "优先权审查状态未确认",
                f"优先权类型 {r.priority_type} 的审查状态为“待核查/无法判断”，"
                "方案中须披露该情形，并由承办人核实权利成立与范围。",
                f"{r.case_no} / {r.creditor}",
            )

    if assets and distribution is not None:
        total_disposal = q2(
            sum((a.disposal_amount for a in assets if a.disposal_amount is not None), ZERO)
        )
        if total_disposal > ZERO and distribution.request.amount > total_disposal:
            report.add(
                "AMOUNT_OVER_ASSET_DISPOSAL",
                LEVEL_WARNING,
                "到位款项高于已登记标的物变价合计",
                f"到位 {distribution.request.amount} 元，标的物处置变价合计 {total_disposal} 元，"
                "请确认款项来源及是否存在未登记的标的物。",
            )

    # ---- 4. 分配金额校验 ----
    if distribution is not None:
        if distribution.execution_fee_overflow:
            report.add(
                "FEE_OVER_AMOUNT",
                LEVEL_ERROR,
                "优先扣除费用高于到位款项",
                f"到位 {distribution.request.amount}，执行费 {distribution.request.execution_fee}，"
                f"诉讼费 {distribution.request.court_costs}",
            )
        if (
            distribution.request.mode == MODE_PROPORTIONAL
            and distribution.ordinary_basis_total <= ZERO
            and distribution.ordinary_allocated > ZERO
        ):
            report.add(
                "BASIS_ZERO",
                LEVEL_ERROR,
                "普通债权比例分配基数为 0 却发生普通分配",
                f"普通债权分配基数合计为 0，却分配了 {distribution.ordinary_allocated} 元，请核查基数口径。",
            )
        if distribution.allocated_total > distribution.distributable:
            report.add(
                "OVER_ALLOCATED",
                LEVEL_ERROR,
                "分配金额超过可分配金额",
                f"分配合计 {distribution.allocated_total}，可分配 {distribution.distributable}",
            )
        if distribution.unallocated != ZERO:
            level = LEVEL_WARNING if distribution.unallocated > ZERO else LEVEL_ERROR
            report.add(
                "UNALLOCATED",
                level,
                "存在未分配余额" if distribution.unallocated > ZERO else "分配出现负余额",
                f"未分配 {distribution.unallocated} 元",
            )
        allocated_ids = {l.claim_id for l in distribution.lines}
        for r in results:
            if r.total_outstanding > ZERO and r.claim_id not in allocated_ids:
                report.add(
                    "CLAIM_NOT_IN_DISTRIBUTION",
                    LEVEL_ERROR,
                    "有剩余债权的案件未参与分配",
                    f"剩余债权 {r.total_outstanding}",
                    f"{r.case_no} / {r.creditor}",
                )
        for line in distribution.lines:
            if line.total > line.remaining_before - line.fee_offset:
                report.add(
                    "ALLOC_EXCEEDS_CLAIM",
                    LEVEL_ERROR,
                    "分配金额超过该债权剩余额",
                    f"分配 {line.total}，剩余 {line.remaining_before - line.fee_offset}",
                    f"{line.case_no} / {line.creditor}",
                )
            if line.remaining_after < ZERO:
                report.add(
                    "NEGATIVE_AFTER",
                    LEVEL_ERROR,
                    "分配后剩余债权为负数",
                    f"剩余 {line.remaining_after}",
                    f"{line.case_no} / {line.creditor}",
                )
        for w in distribution.warnings:
            report.add("DISTRIBUTION_WARNING", LEVEL_WARNING, "分配提示", w)

    # ---- 5. 未核实事项（阻断） ----
    for record in fact_records or []:
        if getattr(record, "is_unknown", False):
            question = FACT_BY_KEY.get(record.key)
            report.add(
                "FACT_UNVERIFIED",
                LEVEL_ERROR,
                f"关键事实未核实：{record.label}",
                f"{question.question if question else ''}"
                "该事实未核实前，规则审查结论不成立，不得生成正式分配方案。",
                record.key,
            )
    if rule_evaluations:
        for ev in rule_evaluations:
            level = _rule_level(ev.rule)
            if ev.status == "applicable" and ev.pending_confirmations:
                report.add(
                    "RULE_UNCONFIRMED",
                    level,
                    f"规则 {ev.rule.id} 尚未人工确认",
                    f"待确认 {len(ev.pending_confirmations)} 项：{ev.rule.title}",
                )
            if ev.status == "undetermined":
                report.add(
                    "RULE_UNDETERMINED",
                    level,
                    f"规则 {ev.rule.id} 无法判断",
                    f"{ev.rule.title}：{'；'.join(ev.reasons) or '缺少判断所需事实'}",
                )
        unverified = [ev.rule.id for ev in rule_evaluations if not getattr(ev.rule, "verified", False)]
        if unverified:
            report.add(
                "RULES_UNVERIFIED",
                LEVEL_INFO,
                "部分规则条文待法律核验",
                f"{len(unverified)} 条规则未标注条文核验日期：{'、'.join(unverified)}。"
                "出具正式方案前应逐条核对现行有效文本。",
            )
    if not results:
        report.add("NO_CLAIMS", LEVEL_ERROR, "没有可分配的债权", "请先录入案件与债权信息")
    debtors = [d for d in (params.get("debtors") or []) if d]
    if len(debtors) > 1:
        report.add(
            "MIXED_DEBTORS",
            LEVEL_WARNING,
            "参与批次包含多个不同的被执行人名称",
            f"检测到被执行人：{'、'.join(debtors)}。请确认系共同/连带被执行人，避免将无关案件混入同一分配方案。",
        )
    if params.get("lpr_verified") is False:
        report.add("LPR_UNVERIFIED", LEVEL_ERROR, "LPR 参数未核对", "使用前请与官方公布值逐条核对")

    if not report.items:
        report.add("ALL_PASS", LEVEL_INFO, "全部复核项通过", "未发现异常")
    return report


def _unapplied(result: ClaimResult) -> Decimal:
    return q2(sum((a.unapplied for a in result.applications), ZERO))


def _rule_level(rule) -> str:
    """按规则库声明的复核等级决定阻断/须披露/提示，默认阻断。"""
    return {"warn": LEVEL_WARNING, "info": LEVEL_INFO}.get(
        getattr(rule, "review_level", ""), LEVEL_ERROR
    )
