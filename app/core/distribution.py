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
BASIS_PRINCIPAL = "principal"
BASIS_TOTAL = "total"

BASIS_LABELS = {
    BASIS_PRINCIPAL: "按尚未清偿本金",
    BASIS_TOTAL: "按剩余债权总额（本金+利息+费用）",
}

# 普通债权的默认顺位
ORDINARY_RANK = 100

# 优先权无法归属到具体标的物时的分组名称
UNASSIGNED_ASSET_LABEL = "未归属具体标的物"
UNKNOWN_ASSET_LABEL = "未登记的标的物"


@dataclass
class DistributionRequest:
    amount: Decimal                       # 本次到位可分配款项总额
    execution_fee: Decimal = ZERO         # 执行费用（先扣除）
    court_costs: Decimal = ZERO           # 诉讼费/案件受理费（先扣除）
    mode: str = MODE_PROPORTIONAL
    basis: str = BASIS_PRINCIPAL          # 比例分配的基数口径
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
    asset_id: str = ""                    # 优先权对应的执行标的物
    asset_name: str = ""

    @property
    def total(self) -> Decimal:
        return q2(self.priority_amount + self.ordinary_amount)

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
            "remaining_before": str(self.remaining_before),
            "principal_before": str(self.principal_before),
            "costs_before": str(self.costs_before),
            "fee_offset": str(self.fee_offset),
            "basis_weight": str(self.basis_weight),
            "priority_cap": str(self.priority_cap),
            "priority_amount": str(self.priority_amount),
            "ordinary_amount": str(self.ordinary_amount),
            "total": str(self.total),
            "remaining_after": str(self.remaining_after),
            "asset_id": self.asset_id,
            "asset_name": self.asset_name,
            "measure_date": self.measure_date.isoformat() if self.measure_date else None,
        }


@dataclass
class TierResult:
    rank: int
    pool_in: Decimal
    pool_out: Decimal
    paid_total: Decimal
    claim_ids: list[str] = field(default_factory=list)
    asset_id: str = ""
    asset_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "pool_in": str(self.pool_in),
            "pool_out": str(self.pool_out),
            "paid_total": str(self.paid_total),
            "claim_ids": list(self.claim_ids),
            "asset_id": self.asset_id,
            "asset_name": self.asset_name,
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

    @property
    def execution_fee_overflow(self) -> bool:
        return self.request.fee_total > self.request.amount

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
            "settle_ratio": str(self.settle_ratio) if self.settle_ratio is not None else "",
            "settle_ratio_percent": self.settle_ratio_percent,
            "lines": [l.to_dict() for l in self.lines],
            "tiers": [t.to_dict() for t in self.tiers],
            "warnings": list(self.warnings),
            "trace": list(self.trace),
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


def _priority_groups(
    priority_lines: list[AllocationLine],
    assets: list | None,
    warnings: list[str],
) -> list[tuple[str, str, list[AllocationLine]]]:
    """把优先债权按执行标的物归组。

    不同财产的优先权只在本组内比较顺位，绝不跨物混排；无法归属的单独成组，
    保持"待人工确认"状态，由复核环节决定是否阻断。
    """
    assets = list(assets or [])
    if not priority_lines:
        return []
    if not assets or not any(l.asset_id for l in priority_lines):
        return [("", "", priority_lines)]

    known = {a.asset_id for a in assets}
    groups: list[tuple[str, str, list[AllocationLine]]] = []
    for asset in assets:
        group = [l for l in priority_lines if l.asset_id == asset.asset_id]
        if group:
            for line in group:
                line.asset_name = asset.asset_name
            groups.append((asset.asset_id, asset.asset_name, group))
    unknown = [l for l in priority_lines if l.asset_id and l.asset_id not in known]
    if unknown:
        for line in unknown:
            line.asset_name = UNKNOWN_ASSET_LABEL
        warnings.append(
            "存在指向未登记标的物的优先权（"
            + "、".join(sorted({l.asset_id for l in unknown}))
            + "），已单独归组，请人工核实标的物信息。"
        )
        groups.append(("", UNKNOWN_ASSET_LABEL, unknown))
    unassigned = [l for l in priority_lines if not l.asset_id]
    if unassigned:
        groups.append(("", UNASSIGNED_ASSET_LABEL, unassigned))
    return groups


def distribute(
    results: list[ClaimResult],
    request: DistributionRequest,
    rank_of: Callable[[str], int] | None = None,
    assets: list | None = None,
) -> DistributionResult:
    if rank_of is None:
        rank_of = lambda t: int(request.rank_map.get(t, ORDINARY_RANK))  # noqa: E731

    warnings: list[str] = []
    trace: list[str] = []
    assets = list(assets or [])
    asset_by_id = {a.asset_id: a for a in assets}
    asset_cap = {
        a.asset_id: q2(a.disposal_amount)
        for a in assets
        if a.disposal_amount is not None
    }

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
        fee_offset = q2(offsets.get(r.claim_id, ZERO))
        capacity = q2(remaining - fee_offset)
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
                asset_id=r.asset_id if r.is_priority else "",
                asset_name=(
                    asset_by_id[r.asset_id].asset_name
                    if r.is_priority and r.asset_id in asset_by_id
                    else ""
                ),
            )
        )

    pool = distributable
    tiers: list[TierResult] = []

    # ---------- 第一段：优先债权，按标的物归组、组内按顺位逐级清偿 ----------
    if request.settle_priority_first:
        priority_lines = [l for l in lines if l.priority_cap > ZERO]
        asset_paid: dict[str, Decimal] = {}
        for asset_id, asset_name, group in _priority_groups(priority_lines, assets, warnings):
            ranks = sorted({l.priority_rank for l in group})
            for rank in ranks:
                if pool <= ZERO:
                    break
                tier_lines = [l for l in group if l.priority_rank == rank]
                needs = [l.priority_cap for l in tier_lines]
                total_need = sum(needs, ZERO)
                pool_in = pool
                if pool >= total_need:
                    pay = list(needs)
                else:
                    pay = _apply_tie_break(pool, needs, request.tie_break, needs)
                paid = sum(pay, ZERO)
                if asset_id and asset_id in asset_cap:
                    available = q2(asset_cap[asset_id] - asset_paid.get(asset_id, ZERO))
                    if available < paid:
                        pay = _apply_tie_break(max(available, ZERO), needs, request.tie_break, needs)
                        paid = sum(pay, ZERO)
                        warnings.append(
                            f"标的物“{asset_name}”的优先受偿已达到处置变价款 "
                            f"{asset_cap[asset_id]} 元上限，超出部分未在本轮优先受偿，请人工确认。"
                        )
                for l, amount in zip(tier_lines, pay):
                    l.priority_amount = amount
                    pool = q2(pool - amount)
                if asset_id:
                    asset_paid[asset_id] = q2(asset_paid.get(asset_id, ZERO) + paid)
                tiers.append(
                    TierResult(
                        rank=rank,
                        pool_in=pool_in,
                        pool_out=q2(pool),
                        paid_total=q2(paid),
                        claim_ids=[l.claim_id for l in tier_lines],
                        asset_id=asset_id,
                        asset_name=asset_name,
                    )
                )
                where = f"标的物“{asset_name}”" if asset_name else ""
                trace.append(
                    f"{where}顺位 {rank}：需求 {q2(total_need)} 元，可用 {q2(pool_in)} 元，实付 {q2(paid)} 元。"
                )

    # ---------- 第二段：普通债权 ----------
    ordinary_pool = pool
    ordinary_lines = [
        l for l in lines if q2(l.remaining_before - l.fee_offset - l.priority_amount) > ZERO
    ]
    capacities = [
        q2(l.remaining_before - l.fee_offset - l.priority_amount) for l in ordinary_lines
    ]
    ordinary_weights = [min(l.basis_weight, cap) for l, cap in zip(ordinary_lines, capacities)]
    ordinary_basis_total = q2(sum(ordinary_weights, ZERO))
    basis_total = sum((l.basis_weight for l in lines), ZERO)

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
    )
