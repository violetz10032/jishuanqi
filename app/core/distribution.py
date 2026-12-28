"""执行款分配引擎。

支持的分配方式：
- 按债权比例（参与分配，普通债权按比例）
- 按执行措施先后顺序（企业法人路径）
- 优先债权先行（并可多顺位：同顺位不足时按比例或全额）
- 自定义比例 / 自定义金额
- 尾差处理（默认最大余额法，可切换为最大债权法）

分配口径全部写入结果快照，保证"每一分钱从哪里来、到哪里去"可追溯。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Callable

from .models import PRIORITY_NONE
from .money import CENT, ZERO, D, q2, q2_down
from .settlement import ClaimResult

MODE_PROPORTIONAL = "proportional"
MODE_SEQUENTIAL = "sequential"
MODE_CUSTOM = "custom"

MODE_LABELS = {
    MODE_PROPORTIONAL: "按债权比例分配",
    MODE_SEQUENTIAL: "按执行措施先后顺序受偿",
    MODE_CUSTOM: "自定义比例/金额分配",
}

TIE_LARGEST_REMAINDER = "largest_remainder"
TIE_LARGEST_CLAIM = "largest_claim"
TIE_SEQUENCE = "sequence"
TIE_ROUND_HALF_UP = "round_half_up"

TIE_LABELS = {
    TIE_LARGEST_REMAINDER: "最大余额法（按小数余额）",
    TIE_LARGEST_CLAIM: "最大债权法（按债权额）",
    TIE_SEQUENCE: "按案件顺序",
    TIE_ROUND_HALF_UP: "逐笔四舍五入（差额最后调整）",
}

# 普通债权按比例分配时的计算基数
BASIS_MONEY_DEBT = "money_debt"
BASIS_PRINCIPAL = "principal"
BASIS_TOTAL = "total"

BASIS_LABELS = {
    BASIS_MONEY_DEBT: "按判决确定的金钱债务（分段清偿加倍利息）",
    BASIS_PRINCIPAL: "按尚未清偿本金",
    BASIS_TOTAL: "按剩余债权总额（本金+利息+费用）",
}

# 普通债权的默认顺位
ORDINARY_RANK = 100


@dataclass
class DistributionRequest:
    amount: Decimal                       # 本次到位可分配款项总额
    execution_fee: Decimal = ZERO         # 执行费用（先扣除）
    court_costs: Decimal = ZERO           # 诉讼费/案件受理费（先扣除）
    mode: str = MODE_PROPORTIONAL
    basis: str = BASIS_MONEY_DEBT         # 比例分配的基数口径
    settle_priority_first: bool = True    # 是否先清偿优先债权
    tie_break: str = TIE_LARGEST_REMAINDER
    custom_weights: dict[str, Decimal] = field(default_factory=dict)
    custom_is_percentage: bool = True
    rank_map: dict[str, int] = field(default_factory=dict)
    enforcement_date: date | None = None  # 分配基准日（仅记录）
    fee_case_no: str = ""                 # 上述费用所属案件（文书表述用）
    fee_offsets_claim: bool = False       # 费用是否冲抵该案债权的"费用"项，避免重复受偿
    note: str = ""

    def __post_init__(self) -> None:
        self.amount = D(self.amount)
        self.execution_fee = D(self.execution_fee)
        self.court_costs = D(self.court_costs)
        if self.amount < 0:
            raise ValueError("到位款项不能为负数")
        if self.execution_fee < 0:
            raise ValueError("执行费用不能为负数")
        if self.court_costs < 0:
            raise ValueError("诉讼费不能为负数")
        if self.mode not in MODE_LABELS:
            raise ValueError(f"未知的分配方式：{self.mode}")
        if self.basis not in BASIS_LABELS:
            raise ValueError(f"未知的分配基数：{self.basis}")

    @property
    def fee_total(self) -> Decimal:
        """优先扣除的费用合计（执行费 + 诉讼费）。"""
        return q2(self.execution_fee + self.court_costs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "amount": str(self.amount),
            "execution_fee": str(self.execution_fee),
            "court_costs": str(self.court_costs),
            "fee_total": str(self.fee_total),
            "mode": self.mode,
            "mode_label": MODE_LABELS.get(self.mode, self.mode),
            "basis": self.basis,
            "basis_label": BASIS_LABELS.get(self.basis, self.basis),
            "settle_priority_first": self.settle_priority_first,
            "tie_break": self.tie_break,
            "tie_break_label": TIE_LABELS.get(self.tie_break, self.tie_break),
            "custom_weights": {k: str(v) for k, v in self.custom_weights.items()},
            "custom_is_percentage": self.custom_is_percentage,
            "rank_map": dict(self.rank_map),
            "enforcement_date": self.enforcement_date.isoformat() if self.enforcement_date else None,
            "fee_case_no": self.fee_case_no,
            "fee_offsets_claim": self.fee_offsets_claim,
            "note": self.note,
        }


@dataclass
class AllocationLine:
    claim_id: str
    creditor: str
    case_no: str
    priority_type: str
    priority_rank: int
    remaining_before: Decimal
    priority_cap: Decimal
    priority_amount: Decimal
    ordinary_amount: Decimal
    measure_date: date | None
    principal_before: Decimal = ZERO      # 尚未清偿本金
    costs_before: Decimal = ZERO          # 尚未清偿费用（诉讼费等）
    fee_offset: Decimal = ZERO            # 已由优先扣除费用冲抵的金额
    basis_weight: Decimal = ZERO          # 参与比例分配的基数
    priority_asset_id: str = ""           # 优先权对应的执行标的物（asset 模式）
    general_interest_before: Decimal = ZERO           # 尚未清偿一般债务利息
    double_interest_before: Decimal = ZERO            # 尚未清偿加倍部分债务利息
    money_debt_before: Decimal = ZERO                 # 尚未清偿金钱债务（本金+一般利息+费用-费用冲抵）
    ordinary_money_debt_amount: Decimal = ZERO        # 普通分配第一段：清偿金钱债务金额
    ordinary_double_interest_amount: Decimal = ZERO   # 普通分配第二段：清偿加倍利息金额
    reserved_amount: Decimal = ZERO                   # 预留金额（内部办案参考：逾期未申请优先权份额）
    payout_status: str = "payout"                     # payout=本次发放 / reserved=预留（不列为发放）

    @property
    def total(self) -> Decimal:
        return q2(self.priority_amount + self.ordinary_amount)

    @property
    def disbursed_amount(self) -> Decimal:
        return q2(self.total - self.reserved_amount)

    @property
    def remaining_after(self) -> Decimal:
        return q2(self.remaining_before - self.fee_offset - self.total)

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "creditor": self.creditor,
            "case_no": self.case_no,
            "priority_type": self.priority_type,
            "priority_rank": self.priority_rank,
            "priority_asset_id": self.priority_asset_id,
            "remaining_before": str(self.remaining_before),
            "principal_before": str(self.principal_before),
            "costs_before": str(self.costs_before),
            "general_interest_before": str(self.general_interest_before),
            "double_interest_before": str(self.double_interest_before),
            "money_debt_before": str(self.money_debt_before),
            "fee_offset": str(self.fee_offset),
            "basis_weight": str(self.basis_weight),
            "priority_cap": str(self.priority_cap),
            "priority_amount": str(self.priority_amount),
            "ordinary_money_debt_amount": str(self.ordinary_money_debt_amount),
            "ordinary_double_interest_amount": str(self.ordinary_double_interest_amount),
            "ordinary_amount": str(self.ordinary_amount),
            "total": str(self.total),
            "reserved_amount": str(self.reserved_amount),
            "disbursed_amount": str(self.disbursed_amount),
            "payout_status": self.payout_status,
            "remaining_after": str(self.remaining_after),
            "measure_date": self.measure_date.isoformat() if self.measure_date else None,
        }


@dataclass
class TierResult:
    rank: int
    pool_in: Decimal
    pool_out: Decimal
    paid_total: Decimal
    claim_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "pool_in": str(self.pool_in),
            "pool_out": str(self.pool_out),
            "paid_total": str(self.paid_total),
            "claim_ids": list(self.claim_ids),
        }


@dataclass
class PriorityPayment:
    """某一项优先权在特定标的物上的受偿记录。"""

    claim_id: str
    creditor: str
    case_no: str
    asset_id: str
    asset_name: str
    priority_type: str
    priority_rank: int
    cap: Decimal          # 该权利在该标的物上的优先受偿限额（已与剩余债权取小）
    paid: Decimal
    reserved: bool = False  # True 表示逾期未申请优先权预留份额（不列为发放）

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "creditor": self.creditor,
            "case_no": self.case_no,
            "asset_id": self.asset_id,
            "asset_name": self.asset_name,
            "priority_type": self.priority_type,
            "priority_rank": self.priority_rank,
            "cap": str(self.cap),
            "paid": str(self.paid),
            "reserved": self.reserved,
        }


@dataclass
class AssetAllocation:
    """单个执行标的物的分配计算结果（处置款、费用、优先受偿、剩余款项各算各的）。"""

    asset_id: str
    asset_name: str
    asset_type: str
    debtor: str
    gross_received: Decimal
    expense_total: Decimal
    net_proceeds: Decimal
    priority_paid_total: Decimal
    remainder: Decimal
    remainder_to_common: bool | None
    remainder_destination: str   # common_pool / held_unconfirmed / held_declined / none
    priorities: list[PriorityPayment] = field(default_factory=list)
    expense_items: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "asset_name": self.asset_name,
            "asset_type": self.asset_type,
            "debtor": self.debtor,
            "gross_received": str(self.gross_received),
            "expense_total": str(self.expense_total),
            "net_proceeds": str(self.net_proceeds),
            "priority_paid_total": str(self.priority_paid_total),
            "remainder": str(self.remainder),
            "remainder_to_common": self.remainder_to_common,
            "remainder_destination": self.remainder_destination,
            "priorities": [p.to_dict() for p in self.priorities],
            "expense_items": list(self.expense_items),
            "warnings": list(self.warnings),
            "trace": list(self.trace),
        }


@dataclass
class PoolItem:
    """进入（或被排除出）分配资金池的一笔资金来源。"""

    source_id: str
    source_type: str
    source_type_label: str
    asset_id: str
    debtor: str
    amount: Decimal
    included: bool
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "source_type": self.source_type,
            "source_type_label": self.source_type_label,
            "asset_id": self.asset_id,
            "debtor": self.debtor,
            "amount": str(self.amount),
            "included": self.included,
            "reason": self.reason,
        }


@dataclass
class GroupAllocation:
    """一个可共同分配的资金组（单一被执行人，或经确认的共同/连带责任组）。"""

    group_id: str
    debtors: list[str]
    pooled_in: Decimal
    fee_share: Decimal
    distributable: Decimal
    allocated: Decimal
    unallocated: Decimal
    claim_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "debtors": list(self.debtors),
            "pooled_in": str(self.pooled_in),
            "fee_share": str(self.fee_share),
            "distributable": str(self.distributable),
            "allocated": str(self.allocated),
            "unallocated": str(self.unallocated),
            "claim_ids": list(self.claim_ids),
        }


@dataclass
class DistributionResult:
    request: DistributionRequest
    distributable: Decimal
    allocated_total: Decimal
    unallocated: Decimal
    lines: list[AllocationLine]
    tiers: list[TierResult] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)
    basis_total: Decimal = ZERO           # 参与比例分配的基数合计
    ordinary_pool: Decimal = ZERO         # 进入普通债权分配的款项
    ordinary_basis_total: Decimal = ZERO  # 普通债权实际参与比例分配的基数合计
    ordinary_allocated: Decimal = ZERO    # 普通债权实际分配合计
    ordinary_money_debt_basis: Decimal = ZERO      # 第一段：剩余金钱债务基数合计
    ordinary_money_debt_allocated: Decimal = ZERO  # 第一段：金钱债务分配合计
    ordinary_double_basis: Decimal = ZERO          # 第二段：剩余加倍利息基数合计
    ordinary_double_allocated: Decimal = ZERO      # 第二段：加倍利息分配合计
    reserved_total: Decimal = ZERO                 # 预留份额合计（逾期未申请优先权，不列为发放）
    disbursed_total: Decimal = ZERO                # 本次实际发放合计（allocated_total - reserved_total）
    # ---- 多标的物 / 多被执行人模式（asset_mode=True 时填充）----
    asset_mode: bool = False
    asset_results: list[AssetAllocation] = field(default_factory=list)
    pool_items: list[PoolItem] = field(default_factory=list)
    groups: list[GroupAllocation] = field(default_factory=list)
    unknown_source_amount: Decimal = ZERO   # 来源/归属不明、未参与分配的款项
    held_remainder: Decimal = ZERO          # 标的物剩余款项未获确认/按确认不并入而暂不分配的金额
    unattributed_total: Decimal = ZERO      # 因责任关系未确认/主体不明而整体滞留的资金
    blocked_reasons: list[str] = field(default_factory=list)
    reconciliation: dict[str, str] = field(default_factory=dict)

    @property
    def execution_fee_overflow(self) -> bool:
        return self.request.fee_total > self.request.amount

    @property
    def stage1_settle_ratio(self) -> Decimal | None:
        if self.ordinary_money_debt_basis <= ZERO:
            return None
        ratio = self.ordinary_money_debt_allocated / self.ordinary_money_debt_basis
        return min(ratio, Decimal("1")).quantize(Decimal("0.000001"))

    @property
    def stage1_settle_ratio_percent(self) -> str:
        ratio = self.stage1_settle_ratio
        if ratio is None:
            return ""
        return f"{(ratio * 100).quantize(Decimal('0.01'))}%"

    @property
    def stage2_settle_ratio(self) -> Decimal | None:
        if self.ordinary_double_basis <= ZERO or self.ordinary_double_allocated <= ZERO:
            return None
        ratio = self.ordinary_double_allocated / self.ordinary_double_basis
        return min(ratio, Decimal("1")).quantize(Decimal("0.000001"))

    @property
    def stage2_settle_ratio_percent(self) -> str:
        ratio = self.stage2_settle_ratio
        if ratio is None:
            return ""
        return f"{(ratio * 100).quantize(Decimal('0.01'))}%"

    @property
    def settle_ratio(self) -> Decimal | None:
        """清偿率：比例分配下优先取普通债权池实际清偿比例，避免优先受偿含息导致比例失真或超过 100%。"""
        if self.request.mode == MODE_PROPORTIONAL and self.ordinary_basis_total > ZERO:
            ratio = self.ordinary_allocated / self.ordinary_basis_total
            return min(ratio, Decimal("1")).quantize(Decimal("0.000001"))
        if self.basis_total <= ZERO:
            return None
        ratio = self.allocated_total / self.basis_total
        return min(ratio, Decimal("1")).quantize(Decimal("0.000001"))

    @property
    def settle_ratio_percent(self) -> str:
        ratio = self.settle_ratio
        if ratio is None:
            return ""
        return f"{(ratio * 100).quantize(Decimal('0.01'))}%"

    def to_dict(self) -> dict[str, Any]:
        return {
            "request": self.request.to_dict(),
            "distributable": str(self.distributable),
            "allocated_total": str(self.allocated_total),
            "unallocated": str(self.unallocated),
            "basis_total": str(self.basis_total),
            "ordinary_pool": str(self.ordinary_pool),
            "ordinary_basis_total": str(self.ordinary_basis_total),
            "ordinary_allocated": str(self.ordinary_allocated),
            "ordinary_money_debt_basis": str(self.ordinary_money_debt_basis),
            "ordinary_money_debt_allocated": str(self.ordinary_money_debt_allocated),
            "ordinary_double_basis": str(self.ordinary_double_basis),
            "ordinary_double_allocated": str(self.ordinary_double_allocated),
            "reserved_total": str(self.reserved_total),
            "disbursed_total": str(self.disbursed_total),
            "stage1_settle_ratio": str(self.stage1_settle_ratio) if self.stage1_settle_ratio is not None else "",
            "stage1_settle_ratio_percent": self.stage1_settle_ratio_percent,
            "stage2_settle_ratio": str(self.stage2_settle_ratio) if self.stage2_settle_ratio is not None else "",
            "stage2_settle_ratio_percent": self.stage2_settle_ratio_percent,
            "settle_ratio": str(self.settle_ratio) if self.settle_ratio is not None else "",
            "settle_ratio_percent": self.settle_ratio_percent,
            "lines": [l.to_dict() for l in self.lines],
            "tiers": [t.to_dict() for t in self.tiers],
            "warnings": list(self.warnings),
            "trace": list(self.trace),
            "asset_mode": self.asset_mode,
            "asset_results": [a.to_dict() for a in self.asset_results],
            "pool_items": [p.to_dict() for p in self.pool_items],
            "groups": [g.to_dict() for g in self.groups],
            "unknown_source_amount": str(self.unknown_source_amount),
            "held_remainder": str(self.held_remainder),
            "unattributed_total": str(self.unattributed_total),
            "blocked_reasons": list(self.blocked_reasons),
            "reconciliation": dict(self.reconciliation),
        }


def _proportional_split(
    pool: Decimal,
    weights: list[Decimal],
    caps: list[Decimal] | None = None,
) -> list[Decimal]:
    """按权重把 pool 拆分为分，且各份之和严格等于 pool。"""
    caps = list(caps) if caps is not None else list(weights)
    total_weight = sum(weights, ZERO)
    if total_weight <= ZERO or pool <= ZERO:
        return [ZERO for _ in weights]
    raw = [pool * w / total_weight for w in weights]
    base = [min(q2_down(r), c) for r, c in zip(raw, caps)]
    remainder = q2(pool - sum(base, ZERO))
    if remainder <= ZERO:
        return base
    order = sorted(
        range(len(weights)),
        key=lambda i: (-(raw[i] - base[i]), -weights[i], i),
    )
    steps = int(remainder / CENT)
    for k in range(steps):
        shift = k % len(order)
        for j in order[shift:] + order[:shift]:
            if base[j] + CENT <= caps[j]:
                base[j] += CENT
                break
    return base


def _round_half_up_split(
    pool: Decimal,
    weights: list[Decimal],
    caps: list[Decimal] | None = None,
) -> list[Decimal]:
    """逐笔四舍五入，再用差额调整最大的一笔，使合计与可分配额严格相等。

    这是实务文书最常见的口径：每笔按清偿率乘本金后四舍五入到分，
    若因此产生分差，由金额最大的一笔吸收，保证"明细之和 = 合计"。
    """
    caps = list(caps) if caps is not None else list(weights)
    total_weight = sum(weights, ZERO)
    if total_weight <= ZERO or pool <= ZERO:
        return [ZERO for _ in weights]
    raw = [pool * w / total_weight for w in weights]
    base = [min(q2(r), c) for r, c in zip(raw, caps)]
    diff = q2(pool - sum(base, ZERO))
    if diff != ZERO:
        for i in sorted(range(len(weights)), key=lambda i: (-weights[i], i)):
            if diff == ZERO:
                break
            target = base[i] + diff
            target = ZERO if target < ZERO else (caps[i] if target > caps[i] else target)
            diff = q2(diff - (target - base[i]))
            base[i] = target
    return base


def _apply_tie_break(
    pool: Decimal,
    weights: list[Decimal],
    mode: str,
    caps: list[Decimal] | None = None,
) -> list[Decimal]:
    caps = list(caps) if caps is not None else list(weights)
    if mode == TIE_ROUND_HALF_UP:
        return _round_half_up_split(pool, weights, caps)
    if mode == TIE_LARGEST_CLAIM:
        total_weight = sum(weights, ZERO)
        if total_weight <= ZERO or pool <= ZERO:
            return [ZERO for _ in weights]
        raw = [pool * w / total_weight for w in weights]
        base = [min(q2_down(r), c) for r, c in zip(raw, caps)]
        remainder = q2(pool - sum(base, ZERO))
        order = sorted(range(len(weights)), key=lambda i: (-weights[i], i))
        steps = int(remainder / CENT)
        for k in range(steps):
            shift = k % len(order)
            for j in order[shift:] + order[:shift]:
                if base[j] + CENT <= caps[j]:
                    base[j] += CENT
                    break
        return base
    if mode == TIE_SEQUENCE:
        total_weight = sum(weights, ZERO)
        if total_weight <= ZERO or pool <= ZERO:
            return [ZERO for _ in weights]
        raw = [pool * w / total_weight for w in weights]
        base = [min(q2_down(r), c) for r, c in zip(raw, caps)]
        remainder = q2(pool - sum(base, ZERO))
        steps = int(remainder / CENT)
        for _ in range(steps):
            placed = False
            for idx in range(len(base)):
                if base[idx] + CENT <= caps[idx]:
                    base[idx] += CENT
                    placed = True
                    break
            if not placed:
                break
        return base
    return _proportional_split(pool, weights, caps)


def distribute(
    results: list[ClaimResult],
    request: DistributionRequest,
    rank_of: Callable[[str], int] | None = None,
    *,
    assets: list | None = None,
    relations: list | None = None,
    pool_sources: list | None = None,
):
    """分配入口。

    - 未提供执行标的物、责任关系与资金来源时：沿用单池分配（既有桌面/手机行为不变）；
    - 提供任一上述数据时：进入「按标的物独立计算 + 分池 + 多被执行人分组」模式，
      不同标的物上的优先权分别计算，不再合并为全局优先队列。
    """
    if assets or relations or pool_sources:
        from .asset_distribution import distribute_with_assets

        return distribute_with_assets(
            results,
            request,
            rank_of=rank_of,
            assets=list(assets or []),
            relations=list(relations or []),
            pool_sources=list(pool_sources or []),
        )
    return _distribute_legacy(results, request, rank_of=rank_of)


def _distribute_legacy(
    results: list[ClaimResult],
    request: DistributionRequest,
    rank_of: Callable[[str], int] | None = None,
) -> DistributionResult:
    if rank_of is None:
        rank_of = lambda t: int(request.rank_map.get(t, ORDINARY_RANK))  # noqa: E731

    warnings: list[str] = []
    trace: list[str] = []

    fee_total = request.fee_total
    distributable = q2(request.amount - fee_total)
    if distributable < ZERO:
        warnings.append("优先扣除的执行费、诉讼费高于到位款项，可分配金额为 0，请核实费用。")
        distributable = ZERO
    trace.append(
        f"到位款项 {q2(request.amount)} 元，优先扣除执行费 {q2(request.execution_fee)} 元、"
        f"诉讼费 {q2(request.court_costs)} 元（合计 {fee_total} 元），可分配金额 {distributable} 元。"
    )

    # 费用冲抵：只冲抵该案债权的"费用"项，不冲抵本金，避免同一笔费用重复受偿
    offsets: dict[str, Decimal] = {}
    if request.fee_offsets_claim and fee_total > ZERO and request.fee_case_no:
        same_case = [r for r in results if r.case_no == request.fee_case_no]
        if len(same_case) == 1:
            offsets[same_case[0].claim_id] = min(fee_total, q2(same_case[0].outstanding_costs))
            trace.append(f"优先收取的费用 {fee_total} 元冲抵 {request.fee_case_no} 债权中的费用项。")
        elif len(same_case) > 1:
            warnings.append("费用所属案件存在多笔债权，费用冲抵需人工指定到具体债权，本次未冲抵。")

    lines: list[AllocationLine] = []
    for r in results:
        remaining = q2(r.total_outstanding)
        principal_before = q2(r.outstanding_principal)
        costs_before = q2(r.outstanding_costs)
        general_before = q2(r.outstanding_general_interest)
        double_before = q2(r.outstanding_double_interest)
        fee_offset = q2(offsets.get(r.claim_id, ZERO))
        capacity = q2(remaining - fee_offset)
        money_debt_before = max(ZERO, q2(capacity - double_before))
        if r.is_priority:
            rank = int(r.priority_rank) if getattr(r, "priority_rank", None) is not None else rank_of(r.priority_type)
        else:
            rank = ORDINARY_RANK
        if r.is_priority and r.secured_amount is not None:
            cap = min(q2(r.secured_amount), capacity)
        elif r.is_priority:
            cap = capacity
            warnings.append(f"{r.creditor}（{r.case_no}）标注了优先权但未填写优先受偿限额，已按全部剩余债权作为优先限额，请人工确认。")
        else:
            cap = ZERO
        if request.basis == BASIS_PRINCIPAL:
            # 费用冲抵优先冲减费用项，超出部分再冲减本金
            weight = q2(principal_before - max(ZERO, fee_offset - costs_before))
        elif request.basis == BASIS_MONEY_DEBT:
            weight = money_debt_before
        else:
            weight = capacity
        weight = weight if weight > ZERO else ZERO
        lines.append(
            AllocationLine(
                claim_id=r.claim_id,
                creditor=r.creditor,
                case_no=r.case_no,
                priority_type=r.priority_type if r.is_priority else PRIORITY_NONE,
                priority_rank=rank,
                remaining_before=remaining,
                priority_cap=cap,
                priority_amount=ZERO,
                ordinary_amount=ZERO,
                measure_date=r.measure_date,
                principal_before=principal_before,
                costs_before=costs_before,
                fee_offset=fee_offset,
                basis_weight=weight,
                general_interest_before=general_before,
                double_interest_before=double_before,
                money_debt_before=money_debt_before,
            )
        )

    pool = distributable
    tiers: list[TierResult] = []
    overdue_map = {
        r.claim_id: bool(r.is_priority and getattr(r, "priority_overdue_unclaimed", False))
        for r in results
    }

    # ---------- 第一段：优先债权，按顺位逐级清偿 ----------
    if request.settle_priority_first:
        priority_lines = [l for l in lines if l.priority_cap > ZERO]
        ranks = sorted({l.priority_rank for l in priority_lines})
        for rank in ranks:
            if pool <= ZERO:
                break
            group = [l for l in priority_lines if l.priority_rank == rank]
            needs = [l.priority_cap for l in group]
            total_need = sum(needs, ZERO)
            pool_in = pool
            if pool >= total_need:
                pay = needs
            else:
                pay = _apply_tie_break(pool, needs, request.tie_break, needs)
            reserved_notes: list[str] = []
            for l, amount in zip(group, pay):
                l.priority_amount = amount
                pool = q2(pool - amount)
                if overdue_map.get(l.claim_id):
                    l.reserved_amount = q2(amount)
                    l.payout_status = "reserved"
                    reserved_notes.append(
                        f"（其中 {l.creditor} 为已知优先权人逾期未申请，份额 {l.reserved_amount} 元标记为「预留」，不列为本次发放；属内部办案参考）"
                    )
            paid = sum(pay, ZERO)
            tiers.append(
                TierResult(
                    rank=rank,
                    pool_in=pool_in,
                    pool_out=q2(pool),
                    paid_total=q2(paid),
                    claim_ids=[l.claim_id for l in group],
                )
            )
            trace.append(
                f"顺位 {rank}：需求 {q2(total_need)} 元，可用 {q2(pool_in)} 元，实付 {q2(paid)} 元。{''.join(reserved_notes)}"
            )
    for l in lines:
        if overdue_map.get(l.claim_id) and l.payout_status != "reserved":
            l.payout_status = "reserved"

    # ---------- 第二段：普通债权 ----------
    ordinary_pool = pool
    ordinary_lines = [
        l
        for l in lines
        if not overdue_map.get(l.claim_id) and q2(l.remaining_before - l.fee_offset - l.priority_amount) > ZERO
    ]
    capacities = [
        q2(l.remaining_before - l.fee_offset - l.priority_amount) for l in ordinary_lines
    ]
    ordinary_weights = [min(l.basis_weight, cap) for l, cap in zip(ordinary_lines, capacities)]
    ordinary_basis_total = q2(sum(ordinary_weights, ZERO))
    basis_total = sum((l.basis_weight for l in lines), ZERO)
    ordinary_money_debt_basis = ZERO
    ordinary_money_debt_allocated = ZERO
    ordinary_double_basis = ZERO
    ordinary_double_allocated = ZERO

    if pool > ZERO and ordinary_lines:
        if request.mode == MODE_SEQUENTIAL:
            order = sorted(
                range(len(ordinary_lines)),
                key=lambda i: (
                    ordinary_lines[i].measure_date is None,
                    ordinary_lines[i].measure_date or date.max,
                    ordinary_lines[i].case_no,
                    ordinary_lines[i].claim_id,
                ),
            )
            for i in order:
                if pool <= ZERO:
                    break
                need = capacities[i]
                pay = need if need <= pool else pool
                ordinary_lines[i].ordinary_amount = q2(pay)
                pool = q2(pool - pay)
            trace.append("普通债权按执行措施先后顺序依次受偿。")
        elif request.mode == MODE_CUSTOM:
            weights: list[Decimal] = []
            for l, cap in zip(ordinary_lines, capacities):
                w = D(request.custom_weights.get(l.claim_id, "0"))
                if request.custom_is_percentage:
                    weights.append(q2(cap * w / Decimal("100")))
                else:
                    weights.append(q2(min(w, cap)))
            if sum(weights, ZERO) <= ZERO:
                warnings.append("自定义分配权重全部为 0，普通债权未分配，请检查。")
            else:
                total_w = sum(weights, ZERO)
                pool_before_custom = pool
                allocate = pool if pool < total_w else total_w
                pay = _apply_tie_break(allocate, weights, request.tie_break, capacities)
                for l, amount in zip(ordinary_lines, pay):
                    l.ordinary_amount = amount
                    pool = q2(pool - amount)
                if total_w < pool_before_custom and pool > ZERO:
                    warnings.append("自定义分配金额合计小于可分配金额，存在未分配余额。")
                trace.append("普通债权按自定义比例/金额分配。")
        elif request.basis == BASIS_MONEY_DEBT:
            # 优先受偿款先冲该债权的金钱债务，超出部分再冲加倍利息
            rem_moneys: list[Decimal] = []
            rem_doubles: list[Decimal] = []
            for l, cap in zip(ordinary_lines, capacities):
                double_eff = min(l.double_interest_before, max(ZERO, q2(l.remaining_before - l.fee_offset - l.money_debt_before)))
                prio_to_money = min(l.money_debt_before, l.priority_amount)
                prio_to_double = q2(l.priority_amount - prio_to_money)
                rem_money = min(max(ZERO, q2(l.money_debt_before - prio_to_money)), cap)
                rem_double = min(max(ZERO, q2(double_eff - prio_to_double)), q2(cap - rem_money))
                rem_moneys.append(rem_money)
                rem_doubles.append(rem_double)
            ordinary_money_debt_basis = q2(sum(rem_moneys, ZERO))
            ordinary_double_basis = q2(sum(rem_doubles, ZERO))
            if ordinary_money_debt_basis > ZERO and pool > ZERO:
                alloc1 = pool if pool < ordinary_money_debt_basis else ordinary_money_debt_basis
                pay1 = _apply_tie_break(alloc1, rem_moneys, request.tie_break, rem_moneys)
                for l, amount in zip(ordinary_lines, pay1):
                    l.ordinary_money_debt_amount = q2(amount)
                    pool = q2(pool - amount)
                ordinary_money_debt_allocated = q2(sum(pay1, ZERO))
                trace.append(
                    f"普通债权第一段（金钱债务）：基数合计 {ordinary_money_debt_basis} 元，"
                    f"清偿率 {(ordinary_money_debt_allocated / ordinary_money_debt_basis * 100).quantize(Decimal('0.01'))}%，"
                    f"分配 {ordinary_money_debt_allocated} 元，尾差按所选规则补足。"
                )
            if ordinary_double_basis > ZERO and pool > ZERO:
                alloc2 = pool if pool < ordinary_double_basis else ordinary_double_basis
                pay2 = _apply_tie_break(alloc2, rem_doubles, request.tie_break, rem_doubles)
                for l, amount in zip(ordinary_lines, pay2):
                    l.ordinary_double_interest_amount = q2(amount)
                    pool = q2(pool - amount)
                ordinary_double_allocated = q2(sum(pay2, ZERO))
                trace.append(
                    f"普通债权第二段（加倍利息）：基数合计 {ordinary_double_basis} 元，"
                    f"清偿率 {(ordinary_double_allocated / ordinary_double_basis * 100).quantize(Decimal('0.01'))}%，"
                    f"分配 {ordinary_double_allocated} 元，尾差按所选规则补足。"
                )
            for l in ordinary_lines:
                l.ordinary_amount = q2(l.ordinary_money_debt_amount + l.ordinary_double_interest_amount)
            if ordinary_double_allocated > ZERO:
                ordinary_basis_total = q2(ordinary_money_debt_basis + ordinary_double_basis)
                basis_total = ordinary_basis_total
            elif ordinary_money_debt_basis > ZERO:
                ordinary_basis_total = ordinary_money_debt_basis
                basis_total = ordinary_money_debt_basis
            elif ordinary_double_basis > ZERO:
                ordinary_basis_total = ordinary_double_basis
                basis_total = ordinary_double_basis
            else:
                warnings.append("参与分配的债权基数为 0，普通债权未分配，请检查各案金钱债务及加倍利息。")
        else:
            total_w = sum(ordinary_weights, ZERO)
            if total_w <= ZERO:
                warnings.append("参与分配的债权基数为 0，普通债权未分配，请检查各案未清偿本金。")
            else:
                allocate = pool if pool < total_w else total_w
                pay = _apply_tie_break(allocate, ordinary_weights, request.tie_break, capacities)
                for l, amount in zip(ordinary_lines, pay):
                    l.ordinary_amount = amount
                    pool = q2(pool - amount)
                trace.append(
                    f"普通债权{BASIS_LABELS[request.basis]}占比分配，"
                    f"基数合计 {total_w} 元，清偿率 "
                    f"{(allocate / total_w * 100).quantize(Decimal('0.01'))}%，尾差按所选规则补足。"
                )

    ordinary_allocated = q2(sum((l.ordinary_amount for l in lines), ZERO))
    allocated_total = q2(sum((l.total for l in lines), ZERO))
    reserved_total = q2(sum((l.reserved_amount for l in lines), ZERO))
    disbursed_total = q2(allocated_total - reserved_total)
    unallocated = q2(distributable - allocated_total)
    if unallocated < ZERO:
        warnings.append("分配金额合计超过可分配金额，请立即核查。")

    if request.mode == MODE_SEQUENTIAL:
        missing = [l for l in ordinary_lines if l.measure_date is None]
        if missing:
            warnings.append("存在未填写执行措施日期的债权，已排在最后受偿，请核实。")

    for l in lines:
        if l.total > q2(l.remaining_before - l.fee_offset):
            warnings.append(f"{l.creditor} 分配的金额超过其剩余债权，请核查。")

    return DistributionResult(
        request=request,
        distributable=distributable,
        allocated_total=allocated_total,
        unallocated=unallocated,
        lines=lines,
        tiers=tiers,
        warnings=warnings,
        trace=trace,
        basis_total=basis_total,
        ordinary_pool=q2(ordinary_pool),
        ordinary_basis_total=ordinary_basis_total,
        ordinary_allocated=ordinary_allocated,
        ordinary_money_debt_basis=ordinary_money_debt_basis,
        ordinary_money_debt_allocated=ordinary_money_debt_allocated,
        ordinary_double_basis=ordinary_double_basis,
        ordinary_double_allocated=ordinary_double_allocated,
        reserved_total=reserved_total,
        disbursed_total=disbursed_total,
    )
