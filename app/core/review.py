"""结果复核（四级：阻断 / 错误 / 警告 / 提示）。

分级口径（本阶段 P0 重构）：
- BLOCKER（阻断）：存在未核实的关键事实、未确认的必要法律规则、未核对的优先权/标的物/
  责任关系/款项来源等。只要存在一项阻断，就不得导出正式文书，只能导出带
  「草稿／待复核」显著标记的材料。
- ERROR：计算或数据错误，任何导出都不允许。
- WARNING：需要人工注意，但不阻断正式导出。
- INFO：一般提示。

复核项与任务书对应：
1. 债权金额内部勾稽、重复计算；
2. 优先权是否存在、是否关联具体标的物、顺位/登记/限额是否完整并经人工核对；
3. 执行标的物处置金额、实际到账、处置费用、剩余款项归属是否确认；
4. 多被执行人责任关系是否经确认、是否被错误合并；
5. 资金来源是否明确（来源不明的款项不参与分配）；
6. 破产受理、刑事涉财产执行等关键法律事实；
7. 适用法律规则的必要人工确认项（未确认、无法判断均阻断）；
8. LPR 与计息参数核对；
9. 分配金额平衡与闭合校验。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .distribution import (
    BASIS_LABELS,
    BASIS_PRINCIPAL,
    BASIS_TOTAL,
    MODE_PROPORTIONAL,
    DistributionResult,
)
from .models import (
    ASSET_OWNER_CO_OWNED,
    ASSET_OWNER_THIRD_PARTY,
    ASSET_OWNER_UNKNOWN,
    ASSET_STATUS_FAILED,
    DEBTOR_LEGAL_PERSON,
    DEBTOR_TYPE_LABELS,
    FUND_SOURCE_ASSET,
    FUND_SOURCE_COMMON,
    FUND_SOURCE_UNKNOWN,
    LIABILITY_GUARANTEE,
    LIABILITY_JOINT,
    LIABILITY_JOINT_SEVERAL,
    LIABILITY_SOLE,
    LIABILITY_UNKNOWN,
)
from .money import ZERO, D, q2
from .settlement import ClaimResult

LEVEL_BLOCKER = "blocker"
LEVEL_ERROR = "error"
LEVEL_WARNING = "warning"
LEVEL_INFO = "info"

LEVEL_LABELS = {
    LEVEL_BLOCKER: "阻断·须核实",
    LEVEL_ERROR: "错误",
    LEVEL_WARNING: "警告",
    LEVEL_INFO: "提示",
}

# 关键法律事实：三态（是 / 否 / 未核实）。未核实不等于不存在，必须阻断正式文书。
FACT_UNKNOWN = "unknown"
KEY_FACTS: tuple[dict[str, str], ...] = (
    {
        "field": "bankruptcy_accepted",
        "label": "被执行人是否已被裁定受理破产",
        "why": "破产受理后普通债权应通过破产程序受偿，执行中的分配顺序与比例都会改变。",
        "how": "向承办人核实是否已收到破产受理裁定；确认前请保持「未核实」。",
    },
    {
        "field": "cross_criminal",
        "label": "是否涉及刑事裁判涉财产执行",
        "why": "刑民交叉时涉案财物的处置顺序不同，不能直接按普通民事债权分配。",
        "how": "核对是否存在刑事判决涉财产部分，或公安、检察机关的涉案财物函件。",
    },
)


@dataclass
class CheckItem:
    code: str
    level: str
    title: str
    detail: str = ""
    subject: str = ""
    action: str = ""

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
            "action": self.action,
        }


@dataclass
class ReviewReport:
    items: list[CheckItem] = field(default_factory=list)

    def add(self, code: str, level: str, title: str, detail: str = "", subject: str = "", action: str = "") -> None:
        self.items.append(CheckItem(code, level, title, detail, subject, action))

    def add_once(self, code: str, level: str, title: str, detail: str = "", subject: str = "", action: str = "") -> None:
        """相同代码的复核项只保留一条（合并说明），避免引擎与复核重复刷屏。"""
        for item in self.items:
            if item.code == code:
                if detail and detail not in item.detail:
                    item.detail = f"{item.detail}；{detail}" if item.detail else detail
                return
        self.add(code, level, title, detail, subject, action)

    @property
    def blockers(self) -> list[CheckItem]:
        return [i for i in self.items if i.level == LEVEL_BLOCKER]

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
        """不存在计算/数据错误。"""
        return not self.errors

    @property
    def formal_ready(self) -> bool:
        """正式文书条件：无计算错误，且没有任何阻断项。"""
        return self.passed and not self.blockers

    @property
    def codes(self) -> set[str]:
        return {i.code for i in self.items}

    def summary(self) -> str:
        return (
            f"阻断 {len(self.blockers)} 项，错误 {len(self.errors)} 项，"
            f"警告 {len(self.warnings)} 项，提示 {len(self.infos)} 项"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [i.to_dict() for i in self.items],
            "summary": self.summary(),
            "passed": self.passed,
            "formal_ready": self.formal_ready,
            "blocking_codes": sorted({i.code for i in self.blockers}),
        }


PRIORITY_LABEL_OF = {
    "mortgage": "抵押权",
    "pledge": "质权",
    "lien": "留置权",
    "construction": "建设工程价款优先受偿权",
    "home_buyer": "商品房消费者权利",
    "tax": "税收优先权",
    "labor": "职工工资等劳动债权",
    "other": "优先权",
}

_BLOCKER_TITLES = {
    "MIXED_DEBTORS": "多个被执行人之间未确认责任关系",
    "LIABILITY_UNVERIFIED": "责任关系未经人工核对",
    "LIABILITY_TYPE_UNKNOWN": "责任关系类型不明",
    "LIABILITY_UNCOVERED": "被执行人未被经确认的责任关系覆盖",
    "LIABILITY_INCOMPLETE": "责任关系主体与案件对不上",
    "LIABILITY_GUARANTEE_INCOMPLETE": "保证关系信息不完整",
    "LIABILITY_GUARANTEE_MIXED": "保证人自身债务与保证责任混同",
    "LIABILITY_GUARANTEE_MULTIPLE": "保证人存在多项保证责任",
    "LIABILITY_ASSET_SCOPE": "标的物不在责任财产范围内",
    "PRIORITY_ASSET_MISSING": "优先权未关联执行标的物",
    "PRIORITY_ASSET_NOT_FOUND": "优先权关联的标的物不存在",
    "PRIORITY_NO_CAP": "优先受偿限额未填写",
    "PRIORITY_RANK_MISSING": "同一标的物上的优先权顺位未填写",
    "PRIORITY_DEBTOR_MISMATCH": "优先权债权与标的物归属被执行人不一致",
    "PRIORITY_HOLDER_MISMATCH": "优先权主体与申请执行人不一致",
    "PRIORITY_SCOPE_MISSING": "优先权权利范围未填写",
    "PRIORITY_NOT_SETTLED": "存在优先债权但未先行处理",
    "THIRD_PARTY_SECURITY_UNVERIFIED": "第三人提供担保未经人工核实",
    "THIRD_PARTY_REMAINDER_FORBIDDEN": "第三人担保标的物剩余款项不得并入被执行人普通分配",
    "ASSET_REMAINDER_UNCONFIRMED": "标的物剩余款项归属未确认",
    "ASSET_AMOUNT_UNKNOWN": "标的物实际到账金额未填写",
    "ASSET_UNVERIFIED": "标的物信息未经人工核对",
    "ASSET_DEBTOR_MISSING": "标的物未填写财产归属被执行人",
    "ASSET_EXPENSE_OVER": "标的物处置费用高于实际到账金额",
    "ASSET_OWNERSHIP_UNKNOWN": "标的物权属不明",
    "ASSET_CO_OWNED_UNCONFIRMED": "共同财产/共有财产份额尚未人工核实",
    "ASSET_CASE_NOT_FOUND": "标的物关联的执行案件不在本次任务中",
    "ASSET_CASE_DEBTOR_MISMATCH": "标的物关联案件与财产归属被执行人不一致",
    "FUND_SOURCE_UNKNOWN": "执行款来源或归属尚未明确",
    "FUND_SOURCE_UNVERIFIED": "资金来源尚未经人工核实",
    "FUND_DEBTOR_UNKNOWN": "款项归属主体不明",
    "FUND_ASSET_MISMATCH": "资金来源与关联标的物不一致",
    "FEE_OVER_POOL": "执行费、诉讼费高于可分配资金池",
}


def _unapplied(result: ClaimResult) -> Decimal:
    return q2(sum((a.unapplied for a in result.applications), ZERO))


def _split_subject(detail: str) -> tuple[str, str]:
    """从「对象 的/在… 描述」中尽量拆出主体，便于界面展示「涉及」。"""
    for sep in (" 的", " 在", "："):
        if sep in detail:
            head, _, _tail = detail.partition(sep)
            if 0 < len(head) <= 40:
                return head, detail
    return "", detail


def _add_blocked_reasons(report: ReviewReport, distribution: DistributionResult | None) -> None:
    """把分配引擎记录的阻断原因并入复核（同代码合并，不重复）。"""
    if distribution is None:
        return
    for raw in distribution.blocked_reasons:
        code, _, detail = str(raw).partition(":")
        code = code.strip() or "DISTRIBUTION_BLOCKED"
        detail = detail.strip() or str(raw)
        subject, detail2 = _split_subject(detail)
        report.add_once(code, LEVEL_BLOCKER, _BLOCKER_TITLES.get(code, "分配被阻断"), detail2, subject, "")


def _debtors_linked(asset_debtor: str, claim_debtor: str, asset_id: str, liabilities: list) -> bool:
    ad = (asset_debtor or "").strip()
    cd = (claim_debtor or "").strip()
    if not ad or not cd:
        return False
    if ad == cd:
        return True
    for rel in liabilities:
        if not getattr(rel, "verified", False):
            continue
        rel_assets = list(getattr(rel, "asset_ids", None) or [])
        if rel_assets and asset_id not in rel_assets:
            continue
        ltype = getattr(rel, "liability_type", "")
        debtors = list(getattr(rel, "debtors", None) or [])
        if ltype in (LIABILITY_JOINT, LIABILITY_JOINT_SEVERAL):
            if ad in debtors and cd in debtors:
                return True
        elif ltype == LIABILITY_GUARANTEE:
            if ad in debtors and getattr(rel, "principal_debtor", "") == cd and getattr(rel, "limit_amount", None) is not None:
                return True
    return False


def run_review(
    results: list[ClaimResult],
    distribution: DistributionResult | None = None,
    rule_evaluations: list | None = None,
    params: dict[str, Any] | None = None,
    key_facts: dict[str, bool | None] | None = None,
    *,
    cases: list | None = None,
    assets: list | None = None,
    liabilities: list | None = None,
    funds: list | None = None,
) -> ReviewReport:
    report = ReviewReport()
    params = params or {}
    case_list = list(cases or [])
    fund_list = list(funds or [])
    relation_list_all = list(liabilities or [])

    # ---- 1. 债权金额内部勾稽 ----
    for r in results:
        penalty_total = q2(getattr(r, "fixed_penalty_in", ZERO) + getattr(r, "continuous_penalty", ZERO))
        expected_total = q2(r.principal_in + r.court_costs_in + r.general_interest + r.double_interest + penalty_total)
        if expected_total != q2(r.total_claim):
            detail = (
                f"本金+费用+一般利息+加倍利息+违约金={expected_total}，记录总额={r.total_claim}"
                if penalty_total > ZERO
                else f"本金+费用+一般利息+加倍利息={expected_total}，记录总额={r.total_claim}"
            )
            report.add(
                "CLAIM_TOTAL_MISMATCH",
                LEVEL_ERROR,
                "债权总额勾稽不一致",
                detail,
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

    # ---- 3. 优先权审查 ----
    asset_list = list(assets or [])
    asset_mode = bool((distribution is not None and distribution.asset_mode) or asset_list or relation_list_all)
    asset_map = {a.asset_id: a for a in asset_list}
    asset_ids = set(asset_map.keys())
    has_priority = any(r.is_priority for r in results)
    if (
        has_priority
        and distribution is not None
        and not distribution.request.settle_priority_first
    ):
        report.add_once(
            "PRIORITY_NOT_SETTLED",
            LEVEL_ERROR,
            "存在优先债权但未先行处理",
            "已录入优先权债权，但本次分配未启用「优先债权先行受偿」",
        )
    for r in results:
        if not r.is_priority:
            continue
        subject = f"{r.case_no} / {r.creditor}"
        aid = r.priority_asset_id
        plabel = PRIORITY_LABEL_OF.get(r.priority_type, r.priority_type)
        if not aid:
            report.add_once(
                "PRIORITY_ASSET_MISSING",
                LEVEL_BLOCKER,
                "优先权未关联执行标的物",
                f"{r.creditor} 的{plabel}未指定对应标的物，不能仅凭文字描述或全局顺位优先受偿。"
                "请编辑该债权并关联具体执行标的物后重新核算。",
                subject,
            )
        elif asset_mode and asset_list and aid not in asset_ids:
            report.add_once(
                "PRIORITY_ASSET_NOT_FOUND",
                LEVEL_BLOCKER,
                "优先权关联的标的物不在本次任务中",
                f"{r.creditor} 的优先权指向标的物 {aid}，但本次任务未录入该标的物。",
                subject,
            )
        if getattr(r, "priority_holder", "") and r.priority_holder.strip() != (r.creditor or "").strip():
            report.add_once(
                "PRIORITY_HOLDER_MISMATCH",
                LEVEL_BLOCKER,
                "优先权主体与申请执行人不一致",
                f"{r.creditor} 填报的优先权主体为「{r.priority_holder}」，须核实权利人主体是否一致。",
                subject,
            )
        if aid and aid in asset_map:
            linked_asset = asset_map[aid]
            claim_debtor = (r.debtor or "").strip()
            asset_debtor = (linked_asset.debtor or "").strip()
            owner_type = getattr(linked_asset, "ownership_type", "debtor")
            share_ok = bool(getattr(linked_asset, "share_confirmed", False))
            if owner_type == ASSET_OWNER_THIRD_PARTY or getattr(r, "priority_third_party_security", False):
                if not (owner_type == ASSET_OWNER_THIRD_PARTY and linked_asset.verified and share_ok and r.priority_verified):
                    report.add_once(
                        "THIRD_PARTY_SECURITY_UNVERIFIED",
                        LEVEL_BLOCKER,
                        "第三人提供担保未经人工核实",
                        f"{r.creditor} 关联的标的物「{linked_asset.asset_name}」涉及第三人提供担保，"
                        "系统不得自动推断权利归属，须人工核实担保合同、物保人及担保范围。",
                        subject,
                    )
            elif claim_debtor and asset_debtor and claim_debtor != asset_debtor:
                if not _debtors_linked(asset_debtor, claim_debtor, aid, relation_list_all):
                    report.add_once(
                        "PRIORITY_DEBTOR_MISMATCH",
                        LEVEL_BLOCKER,
                        "优先权债权与标的物归属被执行人不一致",
                        f"{r.creditor} 所属案件被执行人为「{claim_debtor}」，所关联标的物「{linked_asset.asset_name}」"
                        f"归属「{asset_debtor}」，二者不一致且未经确认共同/连带/担保关系，已阻断。",
                        subject,
                    )
        if r.secured_amount is None:
            report.add_once(
                "PRIORITY_NO_CAP",
                LEVEL_BLOCKER,
                "优先受偿限额未填写",
                f"{r.creditor} 的优先权未填写优先受偿限额（以担保合同、登记簿或判决主文为准），不得按全部剩余债权优先受偿。",
                subject,
            )
        elif r.secured_amount > r.total_outstanding:
            report.add(
                "PRIORITY_CAP_OVER",
                LEVEL_INFO,
                "优先受偿限额高于剩余债权",
                f"限额 {r.secured_amount}，剩余债权 {r.total_outstanding}，按剩余债权处理",
                subject,
            )
        if asset_mode and aid and aid in asset_ids and r.priority_rank is None:
            report.add_once(
                "PRIORITY_RANK_MISSING",
                LEVEL_BLOCKER,
                "优先权顺位未填写",
                f"{r.creditor} 在标的物 {aid} 上的优先顺位未填写，无法确定与其他权利的先后顺序。",
                subject,
            )
        if not r.priority_verified:
            report.add_once(
                "PRIORITY_UNVERIFIED",
                LEVEL_BLOCKER,
                "优先权未经人工核对",
                f"{r.creditor} 的优先权（类型、标的物、顺位、登记、限额）尚未经承办人核对确认。",
                subject,
            )
        if r.priority_type in ("mortgage", "pledge"):
            if r.priority_registered is None:
                report.add_once(
                    "PRIORITY_REGISTRATION_UNKNOWN",
                    LEVEL_BLOCKER,
                    "优先权登记情况未核实",
                    f"{r.creditor} 的{plabel}是否办理登记未填写，影响顺位与对抗效力。",
                    subject,
                )
            elif r.priority_registered and r.priority_registration_date is None:
                report.add(
                    "PRIORITY_REGISTRATION_DATE_MISSING",
                    LEVEL_WARNING,
                    "优先权登记日期未填写",
                    f"{r.creditor} 的优先权已登记但未填登记日期，建议核对登记簿。",
                    subject,
                )
            elif r.priority_registered is False:
                report.add(
                    "PRIORITY_UNREGISTERED",
                    LEVEL_WARNING,
                    "优先权未办理登记",
                    f"{r.creditor} 的优先权标记为未登记，请核实其对抗效力与顺位。",
                    subject,
                )
        if not r.priority_scope:
            report.add_once(
                "PRIORITY_SCOPE_MISSING",
                LEVEL_BLOCKER if (asset_mode and asset_list) else LEVEL_INFO,
                "优先权权利范围未填写",
                f"{r.creditor} 的优先权未填写权利范围（担保范围/工程款范围），须人工核实补充。",
                subject,
            )

    # ---- 4. 执行标的物审查 ----
    case_debtors_by_id: dict[str, str] = {}
    case_debtors_by_no: dict[str, str] = {}
    for c in case_list:
        d = (getattr(c, "debtor", "") or "").strip()
        if getattr(c, "id", ""):
            case_debtors_by_id[c.id] = d
        if getattr(c, "case_no", ""):
            case_debtors_by_no[c.case_no] = d
    for r in results:
        d = (r.debtor or "").strip()
        if r.case_id and r.case_id not in case_debtors_by_id:
            case_debtors_by_id[r.case_id] = d
        if r.case_no and r.case_no not in case_debtors_by_no:
            case_debtors_by_no[r.case_no] = d

    for a in asset_list:
        subject = f"{a.asset_name}（{a.asset_id}）"
        owner_type = getattr(a, "ownership_type", "debtor")
        share_ok = bool(getattr(a, "share_confirmed", False))
        if not a.verified:
            report.add_once(
                "ASSET_UNVERIFIED",
                LEVEL_BLOCKER,
                "标的物信息未经人工核对",
                f"标的物「{a.asset_name}」的权属、处置金额与实际到账金额尚未经承办人核对确认。",
                subject,
            )
        if not (a.debtor or "").strip():
            report.add_once(
                "ASSET_DEBTOR_MISSING",
                LEVEL_BLOCKER,
                "标的物未填写财产归属被执行人",
                f"标的物「{a.asset_name}」未填写归属被执行人，无法确定其处置款用于清偿谁的债务。",
                subject,
            )
        if owner_type == ASSET_OWNER_UNKNOWN:
            report.add_once(
                "ASSET_OWNERSHIP_UNKNOWN",
                LEVEL_BLOCKER,
                "标的物权属不明",
                f"标的物「{a.asset_name}」权属标记为不明，不得自动推断归属，须人工核实。",
                subject,
            )
        elif owner_type == ASSET_OWNER_CO_OWNED and not (a.verified and share_ok):
            report.add_once(
                "ASSET_CO_OWNED_UNCONFIRMED",
                LEVEL_BLOCKER,
                "共同财产/共有财产份额尚未人工核实",
                f"标的物「{a.asset_name}」为共同财产/共有财产，不得自动按全部份额分配，须人工核实共有份额及分割方案。",
                subject,
            )
        elif owner_type == ASSET_OWNER_THIRD_PARTY:
            if not (a.verified and share_ok):
                report.add_once(
                    "THIRD_PARTY_SECURITY_UNVERIFIED",
                    LEVEL_BLOCKER,
                    "第三人提供担保未经人工核实",
                    f"标的物「{a.asset_name}」为第三人提供担保财产，须人工核实担保合同、物保人及担保范围。",
                    subject,
                )
            if a.remainder_to_common is True:
                report.add_once(
                    "THIRD_PARTY_REMAINDER_FORBIDDEN",
                    LEVEL_BLOCKER,
                    "第三人担保标的物剩余款项不得并入被执行人普通分配",
                    f"标的物「{a.asset_name}」为第三人担保财产，清偿担保债权后的剩余款项归物保人所有，不得并入被执行人普通分配资金池。",
                    subject,
                )
        for cid in getattr(a, "execution_case_ids", None) or []:
            if cid not in case_debtors_by_id and cid not in case_debtors_by_no:
                report.add_once(
                    "ASSET_CASE_NOT_FOUND",
                    LEVEL_BLOCKER,
                    "标的物关联的执行案件不在本次任务中",
                    f"标的物「{a.asset_name}」关联案件 {cid} 未纳入本次任务，请核对。",
                    subject,
                )
                continue
            linked_debtor = case_debtors_by_id.get(cid, case_debtors_by_no.get(cid, ""))
            asset_debtor = (a.debtor or "").strip()
            if linked_debtor and asset_debtor and linked_debtor != asset_debtor:
                third_ok = owner_type == ASSET_OWNER_THIRD_PARTY and a.verified and share_ok
                if not third_ok and not _debtors_linked(asset_debtor, linked_debtor, a.asset_id, relation_list_all):
                    report.add_once(
                        "ASSET_CASE_DEBTOR_MISMATCH",
                        LEVEL_BLOCKER,
                        "标的物关联案件与财产归属被执行人不一致",
                        f"标的物「{a.asset_name}」（归属 {asset_debtor}）关联案件 {cid} 的被执行人为 {linked_debtor}，须核实。",
                        subject,
                    )
        if a.actual_received_amount is None and a.status != ASSET_STATUS_FAILED:
            report.add_once(
                "ASSET_AMOUNT_UNKNOWN",
                LEVEL_BLOCKER,
                "标的物实际到账金额未填写",
                f"标的物「{a.asset_name}」未填写实际到账金额，无法计算其可分配处置款。",
                subject,
            )
        if a.actual_received_amount is not None and a.expense_total > a.actual_received_amount:
            report.add_once(
                "ASSET_EXPENSE_OVER",
                LEVEL_ERROR,
                "标的物处置费用高于实际到账金额",
                f"「{a.asset_name}」费用 {a.expense_total} 元 > 实际到账 {a.actual_received_amount} 元。",
                subject,
            )
        if (
            a.actual_received_amount is not None
            and a.disposal_amount is not None
            and a.actual_received_amount > a.disposal_amount
        ):
            report.add(
                "ASSET_RECEIVED_OVER_DISPOSAL",
                LEVEL_WARNING,
                "标的物实际到账高于成交金额",
                f"「{a.asset_name}」成交 {a.disposal_amount} 元，实际到账 {a.actual_received_amount} 元，请核实是否含其他款项。",
                subject,
            )
        if a.remainder_to_common is None and asset_mode and owner_type != ASSET_OWNER_THIRD_PARTY:
            remaining = None
            if distribution is not None and distribution.asset_mode:
                hit = next((x for x in distribution.asset_results if x.asset_id == a.asset_id), None)
                if hit is not None:
                    remaining = hit.remainder
            if remaining is None:
                remaining = a.net_proceeds
            if remaining is not None and remaining > ZERO:
                report.add_once(
                    "ASSET_REMAINDER_UNCONFIRMED",
                    LEVEL_BLOCKER,
                    "标的物剩余款项归属未确认",
                    f"标的物「{a.asset_name}」剩余款项 {remaining} 元是否并入普通债权分配资金池，须经人工确认。",
                    subject,
                )

    # ---- 4.5 资金来源审查 ----
    fund_combos: dict[tuple, int] = {}
    for f in fund_list:
        ftype = getattr(f, "source_type", FUND_SOURCE_COMMON)
        famount = q2(D(getattr(f, "amount", ZERO)))
        if famount <= ZERO:
            continue
        combo = (
            ftype,
            (getattr(f, "debtor", "") or "").strip(),
            str(famount),
            (getattr(f, "source_name", "") or "").strip(),
            (getattr(f, "asset_id", "") or "").strip(),
        )
        fund_combos[combo] = fund_combos.get(combo, 0) + 1
        fsubject = f"资金来源 {getattr(f, 'source_id', '')}"
        if ftype == FUND_SOURCE_UNKNOWN:
            report.add_once(
                "FUND_SOURCE_UNKNOWN",
                LEVEL_BLOCKER,
                "执行款来源或归属尚未明确",
                f"{fsubject} 金额 {famount} 元来源或归属尚未明确，未参与分配，须人工核实。",
                fsubject,
            )
            continue
        if not getattr(f, "verified", False):
            report.add_once(
                "FUND_SOURCE_UNVERIFIED",
                LEVEL_BLOCKER,
                "资金来源尚未经人工核实",
                f"{fsubject}（归属被执行人：{getattr(f, 'debtor', '') or '未填'}，金额 {famount} 元）尚未经承办人核实确认；"
                "单一被执行人仅说明归属对象，不代表资金到账与来源已经核实，核实前只能生成草稿。",
                fsubject,
            )
        if ftype == FUND_SOURCE_COMMON and not (getattr(f, "debtor", "") or "").strip():
            report.add_once(
                "FUND_DEBTOR_UNKNOWN",
                LEVEL_BLOCKER,
                "款项归属主体不明",
                f"{fsubject} 金额 {famount} 元未填写对应被执行人，不得自动参与分配。",
                fsubject,
            )
        if ftype == FUND_SOURCE_ASSET:
            faid = (getattr(f, "asset_id", "") or "").strip()
            if not faid or faid not in asset_map:
                report.add_once(
                    "FUND_ASSET_MISMATCH",
                    LEVEL_BLOCKER,
                    "资金来源与关联标的物不一致",
                    f"{fsubject} 指向的标的物 {faid or '（未填）'} 不在本次任务中。",
                    fsubject,
                )
            else:
                linked = asset_map[faid]
                fdebtor = (getattr(f, "debtor", "") or "").strip()
                if fdebtor and linked.debtor and fdebtor != linked.debtor:
                    report.add_once(
                        "FUND_ASSET_MISMATCH",
                        LEVEL_BLOCKER,
                        "资金来源与关联标的物不一致",
                        f"{fsubject} 归属 {fdebtor}，与标的物「{linked.asset_name}」归属 {linked.debtor} 不一致。",
                        fsubject,
                    )
                if linked.actual_received_amount is not None and famount != q2(linked.actual_received_amount):
                    report.add_once(
                        "FUND_ASSET_MISMATCH",
                        LEVEL_BLOCKER,
                        "资金来源与关联标的物不一致",
                        f"{fsubject} 金额 {famount} 元与标的物「{linked.asset_name}」实际到账 {q2(linked.actual_received_amount)} 元不一致。",
                        fsubject,
                    )
    for combo, count in fund_combos.items():
        if count > 1:
            report.add(
                "DUPLICATE_FUND_SOURCE",
                LEVEL_WARNING,
                "疑似重复录入资金来源",
                f"同一类型、同一被执行人、同一金额的资金来源出现 {count} 笔：{combo[1] or '未填主体'} / {combo[2]} 元，请核实是否重复录入。",
            )

    # ---- 5. 分配结果校验 ----
    if distribution is not None:
        if distribution.execution_fee_overflow and not distribution.asset_mode:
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
        if (
            distribution.request.mode == MODE_PROPORTIONAL
            and distribution.request.basis in (BASIS_PRINCIPAL, BASIS_TOTAL)
        ):
            report.add_once(
                "NON_DEFAULT_BASIS",
                LEVEL_INFO,
                "当前采用非默认分配基数",
                f"本次比例分配选择了「{BASIS_LABELS.get(distribution.request.basis, distribution.request.basis)}」；"
                "旧基数仅在当事人另有约定时选用，请确认并留存约定依据。",
                action="如当事人无另行约定，建议改回默认「按判决确定的金钱债务（分段清偿加倍利息）」。",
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
        if distribution.asset_mode:
            delta = D(distribution.reconciliation.get("delta", "0") or "0")
            if delta != ZERO:
                report.add(
                    "RECONCILIATION_MISMATCH",
                    LEVEL_ERROR,
                    "资金闭合校验不一致",
                    f"资金合计与各去向差额 {delta} 元，请立即核查。",
                )
            if distribution.unattributed_total > ZERO:
                report.add_once(
                    "UNATTRIBUTED_FUNDS",
                    LEVEL_BLOCKER,
                    "存在归属未定的滞留资金",
                    f"有 {distribution.unattributed_total} 元因责任关系未确认或归属主体不明未参与分配。",
                )
            if distribution.unknown_source_amount > ZERO:
                report.add_once(
                    "FUND_SOURCE_UNKNOWN",
                    LEVEL_BLOCKER,
                    "执行款来源或归属尚未明确",
                    f"有 {distribution.unknown_source_amount} 元来源/归属不明，未参与分配，须人工核实后重新核算。",
                )
            if distribution.held_remainder > ZERO:
                unconfirmed = [a for a in distribution.asset_results if a.remainder_destination == "held_unconfirmed"]
                if unconfirmed:
                    report.add_once(
                        "ASSET_REMAINDER_UNCONFIRMED",
                        LEVEL_BLOCKER,
                        "标的物剩余款项归属未确认",
                        "、".join(f"「{a.asset_name}」{a.remainder} 元" for a in unconfirmed)
                        + " 暂不分配，须确认是否并入普通分配资金池。",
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
        if getattr(distribution, "reserved_total", ZERO) > ZERO or any(
            getattr(l, "payout_status", "payout") == "reserved" for l in distribution.lines
        ):
            report.add_once(
                "PRIORITY_OVERDUE_RESERVED",
                LEVEL_WARNING,
                "存在逾期未申请优先权预留份额",
                f"已知优先权人逾期未申请，预留份额合计 {q2(getattr(distribution, 'reserved_total', ZERO))} 元已标记为「预留」，不列为本次发放；"
                "属内部办案参考（须核对法〔执〕明传〔2026〕3号正式下发原文，不得作为法律依据写入分配方案）。",
                action="请核对优先权人通知送达记录、逾期未申请事实及预留款项提存/管理方案。",
            )
        _add_blocked_reasons(report, distribution)

    # ---- 6. 多被执行人与责任关系 + 主体类型与分配方式匹配 ----
    raw_debtor_types = params.get("debtor_types")
    if raw_debtor_types is not None:
        debtor_types = list(dict.fromkeys(str(dt).strip() for dt in raw_debtor_types if str(dt).strip()))
    else:
        debtor_types = list(
            dict.fromkeys(
                (getattr(c, "debtor_type", "") or "").strip()
                for c in case_list
                if (getattr(c, "debtor_type", "") or "").strip()
            )
        )
    if len(debtor_types) > 1:
        labels = "、".join(DEBTOR_TYPE_LABELS.get(dt, dt) for dt in debtor_types)
        report.add_once(
            "MIXED_DEBTOR_TYPES",
            LEVEL_WARNING,
            "被执行人主体类型混合",
            f"本次任务同时包含多种主体类型（{labels}），适用的参与分配与清偿顺序规则不同，请人工核实是否需要拆分核算。",
            labels,
            "请核对各案主体类型（自然人、其他组织、企业法人），必要时按主体分别核算。",
        )
    elif (
        debtor_types == [DEBTOR_LEGAL_PERSON]
        and distribution is not None
        and distribution.request.mode == MODE_PROPORTIONAL
    ):
        report.add_once(
            "LEGAL_PERSON_PROPORTIONAL_FORBIDDEN",
            LEVEL_ERROR,
            "企业法人不得直接选用「按比例分配」",
            "被执行人为企业法人（未进入破产）时，依法不适用参与分配按比例受偿，应按查封、扣押、冻结先后顺序受偿；当前不能正式导出。",
            "企业法人",
            "请将分配方式改为「按执行措施先后顺序受偿」（或如已裁定受理破产，移交破产程序）。",
        )

    debtors = [d for d in (params.get("debtors") or []) if d]
    if len(debtors) > 1:
        relation_list = list(liabilities or [])
        if not relation_list:
            report.add_once(
                "MIXED_DEBTORS",
                LEVEL_BLOCKER,
                "参与批次包含多个不同的被执行人",
                f"检测到被执行人：{'、'.join(debtors)}。未录入经确认的责任关系，不得将不同被执行人的债务与财产合并分配；"
                "请分别核算，或录入并经人工核对共同/连带/保证/单独责任关系。",
            )
        else:
            covered: set[str] = set()
            for rel in relation_list:
                subject = f"责任关系（{'、'.join(rel.debtors) or '未填主体'}）"
                if rel.liability_type == LIABILITY_UNKNOWN:
                    report.add_once(
                        "LIABILITY_TYPE_UNKNOWN",
                        LEVEL_BLOCKER,
                        "责任关系类型不明",
                        f"{subject} 的责任类型为「待核实」，不能作为合并或分开分配的依据。",
                        subject,
                    )
                    continue
                if not rel.verified:
                    report.add_once(
                        "LIABILITY_UNVERIFIED",
                        LEVEL_BLOCKER,
                        "责任关系未经人工核对",
                        f"{subject} 标注为「{rel.type_label}」，尚未经承办人根据执行依据核对确认。",
                        subject,
                    )
                    continue
                if rel.liability_type == LIABILITY_GUARANTEE:
                    if rel.limit_amount is None or not rel.principal_debtor:
                        report.add_once(
                            "LIABILITY_GUARANTEE_INCOMPLETE",
                            LEVEL_BLOCKER,
                            "保证关系信息不完整",
                            f"{subject} 须填写主债务人与保证责任限额，否则无法确定保证人责任范围。",
                            subject,
                        )
                        continue
                    covered.update(rel.debtors)
                    covered.add(rel.principal_debtor)
                elif rel.liability_type in (LIABILITY_JOINT, LIABILITY_JOINT_SEVERAL, LIABILITY_SOLE):
                    covered.update(rel.debtors)
            uncovered = [d for d in debtors if d not in covered]
            if uncovered:
                report.add_once(
                    "LIABILITY_UNCOVERED",
                    LEVEL_BLOCKER,
                    "被执行人未被经确认的责任关系覆盖",
                    f"被执行人 {'、'.join(uncovered)} 没有经人工核对的责任关系说明其与其他人之间的责任，不得合并分配。",
                )

    # ---- 7. 关键法律事实三态核实 ----
    if key_facts is not None:
        for meta in KEY_FACTS:
            value = key_facts.get(meta["field"])
            if value is None:
                report.add(
                    "KEY_FACT_UNKNOWN",
                    LEVEL_BLOCKER,
                    f"「{meta['label']}」尚未核实",
                    meta["why"],
                    meta["label"],
                    meta["how"],
                )

    # ---- 8. 法律规则适用与必要人工确认 ----
    if rule_evaluations:
        for ev in rule_evaluations:
            if ev.status == "applicable" and ev.pending_confirmations:
                report.add(
                    "RULE_UNCONFIRMED",
                    LEVEL_BLOCKER,
                    f"规则 {ev.rule.id}「{ev.rule.title}」存在未确认的必要事项",
                    f"尚有 {len(ev.pending_confirmations)} 项待确认：{'；'.join(ev.pending_confirmations)}",
                    f"{ev.rule.id} {ev.rule.title}",
                    "打开「人工复核 → 适用规则」，逐项核对并勾选确认后再生成正式文书。",
                )
            if ev.status == "undetermined":
                report.add(
                    "RULE_UNDETERMINED",
                    LEVEL_BLOCKER,
                    f"规则 {ev.rule.id}「{ev.rule.title}」无法判断",
                    "缺少判断所需事实，规则无法确定是否适用；请补充事实或由承办人确认处理方式。",
                    f"{ev.rule.id} {ev.rule.title}",
                    "核对主体类型、优先权、清偿记录等事实；必要时在适用规则中人工确认该规则不适用。",
                )

    # ---- 9. 其他 ----
    if not results:
        report.add("NO_CLAIMS", LEVEL_ERROR, "没有可分配的债权", "请先录入案件与债权信息")
    if params.get("lpr_verified") is False:
        report.add(
            "LPR_UNVERIFIED",
            LEVEL_WARNING,
            "LPR 参数未核对",
            "使用前请与全国银行间同业拆借中心公布的 LPR 逐条核对。",
        )
        if params.get("lpr_used"):
            report.add_once(
                "LPR_REQUIRED_UNVERIFIED",
                LEVEL_BLOCKER,
                "按 LPR 计息的债权尚未核对 LPR 参数",
                "存在按 LPR 倍数/加点计息的利率分段，但 LPR 参数尚未核对，计息金额不能作为正式分配依据。",
                action="在「设置 → LPR 参数」核对官方公布值并勾选确认。",
            )

    if not report.items:
        report.add("ALL_PASS", LEVEL_INFO, "全部复核项通过", "未发现异常")
    return report
