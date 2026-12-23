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

TIE_LABELS = {
    TIE_LARGEST_REMAINDER: "最大余额法（按小数余额）",
    TIE_LARGEST_CLAIM: "最大债权法（按债权额）",
    TIE_SEQUENCE: "按案件顺序",
}

# 普通债权的默认顺位
ORDINARY_RANK = 100


@dataclass
class DistributionRequest:
    amount: Decimal                       # 本次到位可分配款项总额
    execution_fee: Decimal = ZERO         # 执行费用（先扣除）
    mode: str = MODE_PROPORTIONAL
    settle_priority_first: bool = True    # 是否先清偿优先债权
    tie_break: str = TIE_LARGEST_REMAINDER
    custom_weights: dict[str, Decimal] = field(default_factory=dict)
    custom_is_percentage: bool = True
    rank_map: dict[str, int] = field(default_factory=dict)
    enforcement_date: date | None = None  # 分配基准日（仅记录）
    note: str = ""

    def __post_init__(self) -> None:
        self.amount = D(self.amount)
        self.execution_fee = D(self.execution_fee)
        if self.amount < 0:
            raise ValueError("到位款项不能为负数")
        if self.execution_fee < 0:
            raise ValueError("执行费用不能为负数")
        if self.mode not in MODE_LABELS:
            raise ValueError(f"未知的分配方式：{self.mode}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "amount": str(self.amount),
            "execution_fee": str(self.execution_fee),
            "mode": self.mode,
            "mode_label": MODE_LABELS.get(self.mode, self.mode),
            "settle_priority_first": self.settle_priority_first,
            "tie_break": self.tie_break,
            "tie_break_label": TIE_LABELS.get(self.tie_break, self.tie_break),
            "custom_weights": {k: str(v) for k, v in self.custom_weights.items()},
            "custom_is_percentage": self.custom_is_percentage,
            "rank_map": dict(self.rank_map),
            "enforcement_date": self.enforcement_date.isoformat() if self.enforcement_date else None,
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

    @property
    def total(self) -> Decimal:
        return q2(self.priority_amount + self.ordinary_amount)

    @property
    def remaining_after(self) -> Decimal:
        return q2(self.remaining_before - self.total)

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "creditor": self.creditor,
            "case_no": self.case_no,
            "priority_type": self.priority_type,
            "priority_rank": self.priority_rank,
            "remaining_before": str(self.remaining_before),
            "priority_cap": str(self.priority_cap),
            "priority_amount": str(self.priority_amount),
            "ordinary_amount": str(self.ordinary_amount),
            "total": str(self.total),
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
class DistributionResult:
    request: DistributionRequest
    distributable: Decimal
    allocated_total: Decimal
    unallocated: Decimal
    lines: list[AllocationLine]
    tiers: list[TierResult] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)

    @property
    def execution_fee_overflow(self) -> bool:
        return self.request.execution_fee > self.request.amount

    def to_dict(self) -> dict[str, Any]:
        return {
            "request": self.request.to_dict(),
            "distributable": str(self.distributable),
            "allocated_total": str(self.allocated_total),
            "unallocated": str(self.unallocated),
            "lines": [l.to_dict() for l in self.lines],
            "tiers": [t.to_dict() for t in self.tiers],
            "warnings": list(self.warnings),
            "trace": list(self.trace),
        }


def _proportional_split(pool: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """按权重把 pool 拆分为分，且各份之和严格等于 pool。"""
    total_weight = sum(weights, ZERO)
    if total_weight <= ZERO or pool <= ZERO:
        return [ZERO for _ in weights]
    raw = [pool * w / total_weight for w in weights]
    base = [q2_down(r) for r in raw]
    remainder = q2(pool - sum(base, ZERO))
    if remainder <= ZERO:
        return base
    order = sorted(
        range(len(weights)),
        key=lambda i: (-(raw[i] - base[i]), -weights[i], i),
    )
    steps = int(remainder / CENT)
    for k in range(steps):
        idx = order[k % len(order)]
        if base[idx] + CENT <= weights[idx]:
            base[idx] += CENT
        else:
            # 超出该债权余额时顺延到下一个可加的
            for j in order:
                if base[j] + CENT <= weights[j]:
                    base[j] += CENT
                    break
    return base


def _apply_tie_break(pool: Decimal, weights: list[Decimal], mode: str) -> list[Decimal]:
    if mode == TIE_LARGEST_CLAIM:
        total_weight = sum(weights, ZERO)
        if total_weight <= ZERO or pool <= ZERO:
            return [ZERO for _ in weights]
        raw = [pool * w / total_weight for w in weights]
        base = [q2_down(r) for r in raw]
        remainder = q2(pool - sum(base, ZERO))
        order = sorted(range(len(weights)), key=lambda i: (-weights[i], i))
        steps = int(remainder / CENT)
        for k in range(steps):
            idx = order[k % len(order)]
            if base[idx] + CENT <= weights[idx]:
                base[idx] += CENT
        return base
    if mode == TIE_SEQUENCE:
        total_weight = sum(weights, ZERO)
        if total_weight <= ZERO or pool <= ZERO:
            return [ZERO for _ in weights]
        raw = [pool * w / total_weight for w in weights]
        base = [q2_down(r) for r in raw]
        remainder = q2(pool - sum(base, ZERO))
        steps = int(remainder / CENT)
        idx = 0
        while steps > 0 and idx < len(base):
            if base[idx] + CENT <= weights[idx]:
                base[idx] += CENT
                steps -= 1
            idx += 1
        return base
    return _proportional_split(pool, weights)


def distribute(
    results: list[ClaimResult],
    request: DistributionRequest,
    rank_of: Callable[[str], int] | None = None,
) -> DistributionResult:
    if rank_of is None:
        rank_of = lambda t: int(request.rank_map.get(t, ORDINARY_RANK))  # noqa: E731

    warnings: list[str] = []
    trace: list[str] = []

    distributable = q2(request.amount - request.execution_fee)
    if distributable < ZERO:
        warnings.append("执行费用高于到位款项，可分配金额为 0，请核实执行费用。")
        distributable = ZERO
    trace.append(f"到位款项 {q2(request.amount)} 元，扣减执行费用 {q2(request.execution_fee)} 元，可分配金额 {distributable} 元。")

    lines: list[AllocationLine] = []
    for r in results:
        remaining = q2(r.total_outstanding)
        rank = rank_of(r.priority_type) if r.is_priority else ORDINARY_RANK
        if r.is_priority and r.secured_amount is not None:
            cap = min(q2(r.secured_amount), remaining)
        elif r.is_priority:
            cap = remaining
            warnings.append(f"{r.creditor}（{r.case_no}）标注了优先权但未填写优先受偿限额，已按全部剩余债权作为优先限额，请人工确认。")
        else:
            cap = ZERO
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
            )
        )

    by_id = {l.claim_id: l for l in lines}
    pool = distributable
    tiers: list[TierResult] = []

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
                pay = _apply_tie_break(pool, needs, request.tie_break)
            for l, amount in zip(group, pay):
                l.priority_amount = amount
                pool = q2(pool - amount)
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
                f"顺位 {rank}：需求 {q2(total_need)} 元，可用 {q2(pool_in)} 元，实付 {q2(paid)} 元。"
            )

    # ---------- 第二段：普通债权 ----------
    ordinary_lines = [
        l for l in lines if q2(l.remaining_before - l.priority_amount) > ZERO
    ]
    ordinary_weights = [q2(l.remaining_before - l.priority_amount) for l in ordinary_lines]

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
                need = ordinary_weights[i]
                pay = need if need <= pool else pool
                ordinary_lines[i].ordinary_amount = q2(pay)
                pool = q2(pool - pay)
            trace.append("普通债权按执行措施先后顺序依次受偿。")
        elif request.mode == MODE_CUSTOM:
            weights: list[Decimal] = []
            for l, w_remaining in zip(ordinary_lines, ordinary_weights):
                w = D(request.custom_weights.get(l.claim_id, "0"))
                if request.custom_is_percentage:
                    weights.append(q2(w_remaining * w / Decimal("100")))
                else:
                    weights.append(q2(min(w, w_remaining)))
            if sum(weights, ZERO) <= ZERO:
                warnings.append("自定义分配权重全部为 0，普通债权未分配，请检查。")
            else:
                total_w = sum(weights, ZERO)
                cap = pool if pool < total_w else total_w
                pay = _apply_tie_break(cap, weights, request.tie_break)
                for l, amount in zip(ordinary_lines, pay):
                    l.ordinary_amount = amount
                    pool = q2(pool - amount)
                if total_w < pool:
                    warnings.append("自定义分配金额合计小于可分配金额，存在未分配余额。")
                trace.append("普通债权按自定义比例/金额分配。")
        else:
            total_need = sum(ordinary_weights, ZERO)
            cap = pool if pool < total_need else total_need
            pay = _apply_tie_break(cap, ordinary_weights, request.tie_break)
            for l, amount in zip(ordinary_lines, pay):
                l.ordinary_amount = amount
                pool = q2(pool - amount)
            trace.append("普通债权按债权额比例分配，尾差按所选规则补足。")

    allocated_total = q2(sum((l.total for l in lines), ZERO))
    unallocated = q2(distributable - allocated_total)
    if unallocated < ZERO:
        warnings.append("分配金额合计超过可分配金额，请立即核查。")

    if request.mode == MODE_SEQUENTIAL:
        missing = [l for l in ordinary_lines if l.measure_date is None]
        if missing:
            warnings.append("存在未填写执行措施日期的债权，已排在最后受偿，请核实。")

    for l in lines:
        if l.total > l.remaining_before:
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
    )
