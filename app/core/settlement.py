"""核算引擎：本金、一般债务利息、加倍部分债务利息、清偿抵充。

法律依据（详见 app/rules/rules.json）：
- 一般债务利息：《最高人民法院关于执行程序中计算迟延履行期间的债务利息
  适用法律若干问题的解释》（法释〔2014〕8 号）第 1 条第 2 款
- 加倍部分债务利息：同上第 1 条第 1 款（日万分之一点七五）、第 2 条（起算）、
  第 3 条（截止）
- 清偿抵充：法释〔2014〕8 号第 4 条 + 《民法典》第 561 条

重要说明（对应开发纪律第 3 条）：
本引擎只做"按已确认规则发生的算术运算"。所有存在法律争议的口径
（起算日是否含届满当日、加倍部分基数是否包含诉讼费、抵充顺序等）
一律做成显式参数，默认值仅代表常见做法，必须由使用人确认，
且会被完整写入核算快照，保证结果可追溯。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from .calendar_utils import d2s, half_open_end
from .interest import LprTable, detect_segment_overlaps, resolve_annual_rate
from .models import (
    PAY_AUCTION,
    PAY_SEIZURE,
    PRIORITY_NONE,
    Case,
    Claim,
    Payment,
)
from .money import ZERO, D, q2

BUCKETS = ("cost", "general_interest", "principal", "double_interest")
BUCKETS_COMBINED = ("cost", "principal_and_interest", "double_interest")
DEFAULT_ALLOCATION_ORDER = ("cost", "general_interest", "principal", "double_interest")

ALLOCATION_ORDER_OPTIONS: tuple[tuple[str, str], ...] = (
    ("cost,general_interest,principal,double_interest", "费用→一般利息→本金→加倍利息（默认）"),
    ("cost,principal,general_interest,double_interest", "费用→本金→一般利息→加倍利息（先本后息）"),
    ("cost,principal_and_interest,double_interest", "费用→本息并还→加倍利息（办案口径）"),
    ("cost,general_interest,double_interest,principal", "费用→一般利息→加倍利息→本金"),
    ("principal,cost,general_interest,double_interest", "本金→费用→一般利息→加倍利息"),
)

# 加倍部分债务利息日利率：万分之一点七五
DOUBLE_RATE_DAILY = Decimal("0.000175")

# 加倍部分债务利息起算口径
START_NEXT_DAY = "next_day"        # 履行期限届满之次日（实务通行）
START_EXPIRY_DAY = "expiry_date"   # 履行期限届满之日（法释条文表述）


@dataclass(frozen=True)
class EngineParams:
    """核算口径参数。全部进入快照，可逐项追溯。"""

    day_basis: int = 365
    double_rate_daily: Decimal = DOUBLE_RATE_DAILY
    double_start_rule: str = START_NEXT_DAY
    double_base_includes_costs: bool = False
    double_base_includes_fixed_interest: bool = False
    allocation_order: tuple[str, ...] = DEFAULT_ALLOCATION_ORDER

    def __post_init__(self) -> None:
        if self.day_basis not in (360, 365):
            raise ValueError("day_basis 只能是 360 或 365")
        if self.double_start_rule not in (START_NEXT_DAY, START_EXPIRY_DAY):
            raise ValueError("double_start_rule 取值非法")
        sorted_order = sorted(self.allocation_order)
        if sorted_order not in (sorted(BUCKETS), sorted(BUCKETS_COMBINED)):
            raise ValueError(
                "allocation_order 必须是 cost/general_interest/principal/double_interest "
                "或 cost/principal_and_interest/double_interest 的排列"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "day_basis": self.day_basis,
            "double_rate_daily": str(self.double_rate_daily),
            "double_start_rule": self.double_start_rule,
            "double_base_includes_costs": self.double_base_includes_costs,
            "double_base_includes_fixed_interest": self.double_base_includes_fixed_interest,
            "allocation_order": list(self.allocation_order),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EngineParams":
        return cls(
            day_basis=int(data.get("day_basis", 365)),
            double_rate_daily=D(data.get("double_rate_daily", "0.000175")),
            double_start_rule=data.get("double_start_rule", START_NEXT_DAY),
            double_base_includes_costs=bool(data.get("double_base_includes_costs", False)),
            double_base_includes_fixed_interest=bool(data.get("double_base_includes_fixed_interest", False)),
            allocation_order=tuple(data.get("allocation_order", DEFAULT_ALLOCATION_ORDER)),
        )


@dataclass
class AccrualInterval:
    start: date
    end: date          # 闭区间末日
    days: int
    principal_base: Decimal
    annual_rate: Decimal
    general_interest: Decimal
    double_base: Decimal
    double_interest: Decimal
    rate_label: str = ""
    continuous_penalty: Decimal = ZERO

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": d2s(self.start),
            "end": d2s(self.end),
            "days": self.days,
            "principal_base": str(self.principal_base),
            "annual_rate": str(self.annual_rate),
            "general_interest": str(self.general_interest),
            "double_base": str(self.double_base),
            "double_interest": str(self.double_interest),
            "rate_label": self.rate_label,
            "continuous_penalty": str(self.continuous_penalty),
        }


@dataclass
class PaymentApplication:
    date: date
    amount: Decimal
    kind: str
    to_cost: Decimal = ZERO
    to_general_interest: Decimal = ZERO
    to_principal: Decimal = ZERO
    to_double_interest: Decimal = ZERO
    unapplied: Decimal = ZERO
    note: str = ""
    to_fixed_penalty: Decimal = ZERO
    to_continuous_penalty: Decimal = ZERO

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": d2s(self.date),
            "amount": str(self.amount),
            "kind": self.kind,
            "to_cost": str(self.to_cost),
            "to_general_interest": str(self.to_general_interest),
            "to_principal": str(self.to_principal),
            "to_double_interest": str(self.to_double_interest),
            "unapplied": str(self.unapplied),
            "note": self.note,
            "to_fixed_penalty": str(self.to_fixed_penalty),
            "to_continuous_penalty": str(self.to_continuous_penalty),
        }


@dataclass
class ClaimResult:
    claim_id: str
    creditor: str
    case_id: str
    case_no: str
    principal_in: Decimal
    court_costs_in: Decimal
    fixed_interest_in: Decimal
    general_interest: Decimal
    double_interest: Decimal
    total_claim: Decimal
    total_paid: Decimal
    outstanding_principal: Decimal
    outstanding_costs: Decimal
    outstanding_general_interest: Decimal
    outstanding_double_interest: Decimal
    priority_type: str = PRIORITY_NONE
    priority_rank: int | None = None
    secured_amount: Decimal | None = None
    measure_date: date | None = None
    intervals: list[AccrualInterval] = field(default_factory=list)
    applications: list[PaymentApplication] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # ---- 分配所需的案件与优先权上下文（随核算结果进入快照，便于复核与追溯）----
    debtor: str = ""
    priority_asset_id: str = ""
    priority_verified: bool = False
    priority_registered: bool | None = None
    priority_registration_date: date | None = None
    priority_scope: str = ""
    priority_subject: str = ""
    priority_holder: str = ""
    priority_third_party_security: bool = False
    # ---- 违约金（内部办案参考：法〔执〕明传〔2026〕3号 第20条）----
    fixed_penalty_in: Decimal = ZERO
    continuous_penalty_in: Decimal = ZERO
    continuous_penalty: Decimal = ZERO
    outstanding_fixed_penalty: Decimal = ZERO
    outstanding_continuous_penalty: Decimal = ZERO
    priority_overdue_unclaimed: bool = False

    @property
    def total_outstanding(self) -> Decimal:
        return (
            self.outstanding_principal
            + self.outstanding_costs
            + self.outstanding_general_interest
            + self.outstanding_double_interest
            + self.outstanding_fixed_penalty
            + self.outstanding_continuous_penalty
        )

    @property
    def is_priority(self) -> bool:
        return self.priority_type not in ("", PRIORITY_NONE)

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "creditor": self.creditor,
            "case_id": self.case_id,
            "case_no": self.case_no,
            "principal_in": str(self.principal_in),
            "court_costs_in": str(self.court_costs_in),
            "fixed_interest_in": str(self.fixed_interest_in),
            "general_interest": str(self.general_interest),
            "double_interest": str(self.double_interest),
            "total_claim": str(self.total_claim),
            "total_paid": str(self.total_paid),
            "outstanding_principal": str(self.outstanding_principal),
            "outstanding_costs": str(self.outstanding_costs),
            "outstanding_general_interest": str(self.outstanding_general_interest),
            "outstanding_double_interest": str(self.outstanding_double_interest),
            "total_outstanding": str(self.total_outstanding),
            "priority_type": self.priority_type,
            "priority_rank": self.priority_rank,
            "secured_amount": str(self.secured_amount) if self.secured_amount is not None else None,
            "measure_date": d2s(self.measure_date),
            "intervals": [i.to_dict() for i in self.intervals],
            "applications": [a.to_dict() for a in self.applications],
            "warnings": list(self.warnings),
            "debtor": self.debtor,
            "priority_asset_id": self.priority_asset_id,
            "priority_verified": self.priority_verified,
            "priority_registered": self.priority_registered,
            "priority_registration_date": d2s(self.priority_registration_date),
            "priority_scope": self.priority_scope,
            "priority_subject": self.priority_subject,
            "priority_holder": self.priority_holder,
            "priority_third_party_security": self.priority_third_party_security,
            "fixed_penalty_in": str(self.fixed_penalty_in),
            "continuous_penalty_in": str(self.continuous_penalty_in),
            "continuous_penalty": str(self.continuous_penalty),
            "outstanding_fixed_penalty": str(self.outstanding_fixed_penalty),
            "outstanding_continuous_penalty": str(self.outstanding_continuous_penalty),
            "priority_overdue_unclaimed": self.priority_overdue_unclaimed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ClaimResult":
        r = cls(
            claim_id=data["claim_id"],
            creditor=data.get("creditor", ""),
            case_id=data.get("case_id", ""),
            case_no=data.get("case_no", ""),
            principal_in=D(data.get("principal_in", "0")),
            court_costs_in=D(data.get("court_costs_in", "0")),
            fixed_interest_in=D(data.get("fixed_interest_in", "0")),
            general_interest=D(data.get("general_interest", "0")),
            double_interest=D(data.get("double_interest", "0")),
            total_claim=D(data.get("total_claim", "0")),
            total_paid=D(data.get("total_paid", "0")),
            outstanding_principal=D(data.get("outstanding_principal", "0")),
            outstanding_costs=D(data.get("outstanding_costs", "0")),
            outstanding_general_interest=D(data.get("outstanding_general_interest", "0")),
            outstanding_double_interest=D(data.get("outstanding_double_interest", "0")),
            priority_type=data.get("priority_type", PRIORITY_NONE),
            priority_rank=int(data["priority_rank"]) if data.get("priority_rank") is not None else None,
            secured_amount=D(data["secured_amount"]) if data.get("secured_amount") else None,
            measure_date=date.fromisoformat(data["measure_date"]) if data.get("measure_date") else None,
            warnings=list(data.get("warnings", [])),
            debtor=data.get("debtor", ""),
            priority_asset_id=data.get("priority_asset_id", ""),
            priority_verified=bool(data.get("priority_verified", False)),
            priority_registered=data.get("priority_registered"),
            priority_registration_date=(
                date.fromisoformat(data["priority_registration_date"])
                if data.get("priority_registration_date")
                else None
            ),
            priority_scope=data.get("priority_scope", ""),
            priority_subject=data.get("priority_subject", ""),
            priority_holder=data.get("priority_holder", ""),
            priority_third_party_security=bool(data.get("priority_third_party_security", False)),
            fixed_penalty_in=D(data.get("fixed_penalty_in", "0")),
            continuous_penalty_in=D(data.get("continuous_penalty_in", "0")),
            continuous_penalty=D(data.get("continuous_penalty", "0")),
            outstanding_fixed_penalty=D(data.get("outstanding_fixed_penalty", "0")),
            outstanding_continuous_penalty=D(data.get("outstanding_continuous_penalty", "0")),
            priority_overdue_unclaimed=bool(data.get("priority_overdue_unclaimed", False)),
        )
        r.intervals = [
            AccrualInterval(
                start=date.fromisoformat(i["start"]),
                end=date.fromisoformat(i["end"]),
                days=int(i["days"]),
                principal_base=D(i["principal_base"]),
                annual_rate=D(i["annual_rate"]),
                general_interest=D(i["general_interest"]),
                double_base=D(i["double_base"]),
                double_interest=D(i["double_interest"]),
                rate_label=i.get("rate_label", ""),
                continuous_penalty=D(i.get("continuous_penalty", "0")),
            )
            for i in data.get("intervals", [])
        ]
        r.applications = [
            PaymentApplication(
                date=date.fromisoformat(a["date"]),
                amount=D(a["amount"]),
                kind=a.get("kind", ""),
                to_cost=D(a.get("to_cost", "0")),
                to_general_interest=D(a.get("to_general_interest", "0")),
                to_principal=D(a.get("to_principal", "0")),
                to_double_interest=D(a.get("to_double_interest", "0")),
                unapplied=D(a.get("unapplied", "0")),
                note=a.get("note", ""),
                to_fixed_penalty=D(a.get("to_fixed_penalty", "0")),
                to_continuous_penalty=D(a.get("to_continuous_penalty", "0")),
            )
            for a in data.get("applications", [])
        ]
        return r


def _apply_payment(payment: Payment, state: dict[str, Decimal], order: tuple[str, ...]) -> PaymentApplication:
    app = PaymentApplication(date=payment.date, amount=q2(payment.amount), kind=payment.kind, note=payment.note)
    remaining = q2(payment.amount)
    for bucket in order:
        if remaining <= ZERO:
            break
        if bucket == "principal_and_interest":
            # 本息并还（办案口径）：一般利息与本金按未清偿额比例冲抵，利息舍入到分，余数归本金
            fixed_avail = state.get("fixed_interest", ZERO)
            accrued_avail = state["general_interest"]
            interest_avail = q2(fixed_avail + accrued_avail)
            principal_avail = state["principal"]
            combined = q2(interest_avail + principal_avail)
            if combined > ZERO:
                if remaining >= combined:
                    take_interest = interest_avail
                    take_principal = principal_avail
                else:
                    take_interest = min(interest_avail, q2(remaining * interest_avail / combined))
                    take_principal = q2(remaining - take_interest)
                    if take_principal > principal_avail:
                        overflow = q2(take_principal - principal_avail)
                        take_principal = principal_avail
                        take_interest = min(interest_avail, q2(take_interest + overflow))
                take_fixed = fixed_avail if fixed_avail < take_interest else take_interest
                take_accrued = q2(take_interest - take_fixed)
                state["fixed_interest"] = q2(fixed_avail - take_fixed)
                state["general_interest"] = q2(accrued_avail - take_accrued)
                state["principal"] = q2(principal_avail - take_principal)
                remaining = q2(remaining - take_interest - take_principal)
                app.to_general_interest = q2(app.to_general_interest + take_interest)
                app.to_principal = q2(app.to_principal + take_principal)
            # 违约金在加倍部分债务利息之前抵充（先连续违约金、后固定违约金）
            cp_avail = state.get("continuous_penalty", ZERO)
            if remaining > ZERO and cp_avail > ZERO:
                take_cp = cp_avail if cp_avail < remaining else remaining
                state["continuous_penalty"] = q2(cp_avail - take_cp)
                remaining = q2(remaining - take_cp)
                app.to_continuous_penalty = q2(app.to_continuous_penalty + take_cp)
            fp_avail = state.get("fixed_penalty", ZERO)
            if remaining > ZERO and fp_avail > ZERO:
                take_fp = fp_avail if fp_avail < remaining else remaining
                state["fixed_penalty"] = q2(fp_avail - take_fp)
                remaining = q2(remaining - take_fp)
                app.to_fixed_penalty = q2(app.to_fixed_penalty + take_fp)
            continue
        if bucket == "general_interest":
            # 先冲抵生效文书已确定的固定利息，再冲抵迟延履行期间新增的一般债务利息，再冲抵连续违约金
            fixed_avail = state.get("fixed_interest", ZERO)
            accrued_avail = state["general_interest"]
            available = q2(fixed_avail + accrued_avail)
            if available > ZERO:
                take = available if available < remaining else remaining
                take_fixed = fixed_avail if fixed_avail < take else take
                take_accrued = q2(take - take_fixed)
                state["fixed_interest"] = q2(fixed_avail - take_fixed)
                state["general_interest"] = q2(accrued_avail - take_accrued)
                remaining = q2(remaining - take)
                app.to_general_interest = take
            cp_avail = state.get("continuous_penalty", ZERO)
            if remaining > ZERO and cp_avail > ZERO:
                take_cp = cp_avail if cp_avail < remaining else remaining
                state["continuous_penalty"] = q2(cp_avail - take_cp)
                remaining = q2(remaining - take_cp)
                app.to_continuous_penalty = q2(app.to_continuous_penalty + take_cp)
            continue
        available = state[bucket]
        if available > ZERO:
            take = available if available < remaining else remaining
            state[bucket] = q2(available - take)
            remaining = q2(remaining - take)
            if bucket == "cost":
                app.to_cost = take
            elif bucket == "principal":
                app.to_principal = take
            else:
                app.to_double_interest = take
        if bucket == "principal":
            fp_avail = state.get("fixed_penalty", ZERO)
            if remaining > ZERO and fp_avail > ZERO:
                take_fp = fp_avail if fp_avail < remaining else remaining
                state["fixed_penalty"] = q2(fp_avail - take_fp)
                remaining = q2(remaining - take_fp)
                app.to_fixed_penalty = q2(app.to_fixed_penalty + take_fp)
    app.unapplied = q2(remaining)
    return app


def compute_claim(
    case: Case,
    claim: Claim,
    cutoff: date,
    lpr: LprTable,
    params: EngineParams | None = None,
) -> ClaimResult:
    params = params or EngineParams()
    warnings: list[str] = []

    # ---- 计息区间 ----
    interest_start = claim.interest_start
    if interest_start is None and claim.rate_segments:
        interest_start = min(s.start for s in claim.rate_segments)
    interest_end = claim.interest_end or cutoff
    if interest_end > cutoff:
        interest_end = cutoff
    if interest_start is None:
        warnings.append("未设置一般债务利息计息起始日，一般债务利息按 0 计算。")
    elif interest_start > interest_end:
        warnings.append("一般债务利息计息起始日晚于截止日，一般债务利息按 0 计算。")
        interest_start = None

    # ---- 加倍部分起算日 ----
    expiry = case.resolved_expiry_date()
    if expiry is None:
        double_start: date | None = None
        warnings.append("未填写履行期限届满日，也未填写生效日与履行期间，加倍部分债务利息未计算。")
    else:
        double_start = expiry if params.double_start_rule == START_EXPIRY_DAY else expiry + timedelta(days=1)

    # ---- 清偿事件 ----
    valid_payments = [p for p in claim.payments if p.date <= cutoff]
    late_payments = [p for p in claim.payments if p.date > cutoff]
    if late_payments:
        warnings.append(
            f"有 {len(late_payments)} 笔清偿发生在核算截止日之后，本次未计入。"
        )
    valid_payments.sort(key=lambda p: (p.date, p.amount))

    # ---- 初始状态（固定利息与新增一般利息、违约金分桶，避免加倍基数把新增一般利息或连续违约金滚入产生复利） ----
    state = {
        "cost": q2(claim.court_costs),
        "fixed_interest": q2(claim.fixed_interest),
        "general_interest": ZERO,
        "continuous_penalty": q2(claim.continuous_penalty),
        "principal": q2(claim.principal),
        "fixed_penalty": q2(claim.fixed_penalty),
        "double_interest": ZERO,
    }

    if detect_segment_overlaps(claim.rate_segments):
        warnings.append("利率分段存在日期重叠，重叠期间已按起始日较晚的分段计息，请核对分段起止日。")

    # ---- 全部利息停止日（口径 A1：不含当日，自该日起停息，仅计至前一日） ----
    effective_stop_date = claim.interest_stop_date
    if getattr(claim, "is_guarantee_claim", False) and getattr(claim, "principal_debtor_bankruptcy_date", None) is not None:
        pd_stop = claim.principal_debtor_bankruptcy_date
        if effective_stop_date is None or pd_stop < effective_stop_date:
            effective_stop_date = pd_stop
        warnings.append(
            f"担保债务按主债务人破产受理日 {pd_stop.isoformat()} 停止计息（不含当日）；"
            "属内部办案参考（须核对破产受理裁定及正式下发原文，不得作为法律依据写入分配方案）。"
        )
    accrual_cap = (
        min(cutoff, effective_stop_date - timedelta(days=1))
        if effective_stop_date is not None
        else cutoff
    )

    # ---- 构建时间轴切点（内部为左闭右开区间） ----
    anchors: list[date] = [cutoff]
    if interest_start:
        anchors.append(interest_start)
    if double_start:
        anchors.append(double_start)
    anchors.extend(p.date for p in valid_payments)
    t0 = min(anchors)

    points: set[date] = {t0, half_open_end(cutoff)}
    if interest_start and t0 <= interest_start <= cutoff:
        points.add(interest_start)
    if double_start and t0 <= double_start <= cutoff:
        points.add(double_start)
    for ex in claim.double_exclusions:
        if t0 <= ex.start <= cutoff:
            points.add(ex.start)
        ex_stop = ex.end + timedelta(days=1)
        if t0 < ex_stop <= half_open_end(cutoff):
            points.add(ex_stop)
    if effective_stop_date is not None and t0 <= effective_stop_date <= half_open_end(cutoff):
        points.add(effective_stop_date)
    for seg in claim.rate_segments:
        if t0 <= seg.start <= cutoff:
            points.add(seg.start)
        if seg.end is not None:
            stop = seg.end + timedelta(days=1)
            if t0 < stop <= half_open_end(cutoff):
                points.add(stop)
    if interest_start and interest_end:
        points.add(half_open_end(interest_end))
    for change in lpr.change_dates(t0, cutoff):
        points.add(change)
    for p in valid_payments:
        points.add(p.date + timedelta(days=1))
    ordered = sorted(d for d in points if t0 <= d <= half_open_end(cutoff))

    intervals: list[AccrualInterval] = []
    applications: list[PaymentApplication] = []
    missing_rate_days = 0
    batch_indices: list[int] = []
    batch_raw_gen: list[Decimal] = []
    batch_raw_cont_pen: list[Decimal] = []
    batch_raw_dbl: list[Decimal] = []

    def _assign_rounded(raw_values: list[Decimal], attr: str) -> Decimal:
        """把批次未舍入利息一次性舍入到分，尾差并入该结算点前最后一个产生利息的区间。"""
        if not raw_values:
            return ZERO
        total = q2(sum(raw_values, ZERO))
        rounded = [q2(v) for v in raw_values]
        diff = q2(total - sum(rounded, ZERO))
        if diff != ZERO:
            active = [k for k, v in enumerate(raw_values) if v > ZERO]
            if not active:
                active = list(range(len(raw_values)))
            for k in reversed(active):
                if diff == ZERO:
                    break
                target = q2(rounded[k] + diff)
                if target < ZERO:
                    diff = q2(diff + rounded[k])
                    rounded[k] = ZERO
                else:
                    rounded[k] = target
                    diff = ZERO
        for idx, val in zip(batch_indices, rounded):
            setattr(intervals[idx], attr, val)
        return total

    def _settle_batch() -> None:
        if not batch_indices:
            return
        total_gen = _assign_rounded(batch_raw_gen, "general_interest")
        total_cp = _assign_rounded(batch_raw_cont_pen, "continuous_penalty")
        total_dbl = _assign_rounded(batch_raw_dbl, "double_interest")
        state["general_interest"] = q2(state["general_interest"] + total_gen)
        state["continuous_penalty"] = q2(state["continuous_penalty"] + total_cp)
        state["double_interest"] = q2(state["double_interest"] + total_dbl)
        batch_indices.clear()
        batch_raw_gen.clear()
        batch_raw_cont_pen.clear()
        batch_raw_dbl.clear()

    cap_enabled = (
        claim.lending_type in ("private_lending", "financial_loan")
        and claim.interest_cap_annual_rate is not None
    )
    if claim.lending_type in ("private_lending", "financial_loan") and claim.interest_cap_annual_rate is None:
        warnings.append(
            "已选择民间借贷/金融借款类型，但未录入利率上限年利率，未执行上限截断（内部办案参考）。"
        )
    cap_day_basis = claim.interest_cap_day_basis or params.day_basis
    cap_truncated_raw = ZERO
    cap_truncated_days = 0

    for a, b in zip(ordered, ordered[1:]):
        days = (b - a).days
        if days <= 0:
            continue
        last_day = b - timedelta(days=1)
        stopped = a > accrual_cap

        # 一般债务利息 / 按比率连续计算的违约金（累计时不舍入，于实际清偿或截止日结算舍入）
        annual_rate = ZERO
        rate_label = ""
        raw_gen = ZERO
        raw_cont_pen = ZERO
        if not stopped and interest_start and interest_start <= a <= interest_end:
            rate, seg = resolve_annual_rate(claim.rate_segments, a, lpr)
            if rate is None:
                missing_rate_days += days
            else:
                annual_rate = rate
                rate_label = getattr(seg, "label", "") or ""
                base = claim.principal if claim.interest_base_fixed else state["principal"]
                if base > ZERO:
                    accrued_val = base * rate / Decimal(params.day_basis) * days
                    if getattr(seg, "is_continuous_penalty", False):
                        raw_cont_pen = accrued_val
                    else:
                        raw_gen = accrued_val

        # 加倍部分债务利息（排除区间为闭区间，排除期间不计加倍利息但一般利息不受影响）
        # 内部办案参考（第20条）：固定数额违约金计入加倍利息基数；连续违约金不计入
        double_base = ZERO
        raw_dbl = ZERO
        excluded_double = any(ex.contains(a) for ex in claim.double_exclusions)
        if not stopped and not excluded_double and double_start and a >= double_start:
            double_base = state["principal"] + state["fixed_penalty"]
            if params.double_base_includes_costs:
                double_base += state["cost"]
            if params.double_base_includes_fixed_interest:
                double_base += state["fixed_interest"]
            if double_base > ZERO:
                raw_dbl = double_base * params.double_rate_daily * days
                if cap_enabled and claim.interest_cap_annual_rate is not None:
                    # 内部办案参考（第16条）：一般利息 + 加倍利息超过支持上限的部分不纳入加倍利息；不调减一般利息
                    cap_base = claim.principal if claim.interest_base_fixed else state["principal"]
                    interval_cap = cap_base * claim.interest_cap_annual_rate / Decimal(cap_day_basis) * days
                    allowed_dbl = interval_cap - raw_gen - raw_cont_pen
                    if allowed_dbl < ZERO:
                        allowed_dbl = ZERO
                    if raw_dbl > allowed_dbl:
                        cap_truncated_raw += raw_dbl - allowed_dbl
                        cap_truncated_days += days
                        raw_dbl = allowed_dbl

        intervals.append(
            AccrualInterval(
                start=a,
                end=last_day,
                days=days,
                principal_base=state["principal"],
                annual_rate=annual_rate,
                general_interest=ZERO,
                double_base=double_base,
                double_interest=ZERO,
                rate_label=rate_label,
                continuous_penalty=ZERO,
            )
        )
        batch_indices.append(len(intervals) - 1)
        batch_raw_gen.append(raw_gen)
        batch_raw_cont_pen.append(raw_cont_pen)
        batch_raw_dbl.append(raw_dbl)

        day_payments = [p for p in valid_payments if p.date == last_day]
        for payment in day_payments:
            if payment.amount > ZERO:
                _settle_batch()
            applications.append(_apply_payment(payment, state, params.allocation_order))

    _settle_batch()

    if cap_truncated_raw > ZERO:
        warnings.append(
            f"已按借贷利率上限（年 {q2(claim.interest_cap_annual_rate * Decimal('100'))}% / {cap_day_basis} 日基准）"
            f"截断 {cap_truncated_days} 天加倍部分债务利息约 {q2(cap_truncated_raw)} 元（未调减一般债务利息）；"
            "属内部办案参考（须核对法〔执〕明传〔2026〕3号正式下发原文，不得作为法律依据写入分配方案）。"
        )
    if (
        claim.fixed_penalty > ZERO
        or claim.continuous_penalty > ZERO
        or any(getattr(s, "is_continuous_penalty", False) for s in claim.rate_segments)
    ):
        warnings.append(
            "已按违约金性质区分加倍部分债务利息基数（固定数额违约金计入，按比率连续计算的违约金不计入）；"
            "属内部办案参考（须核对法〔执〕明传〔2026〕3号正式下发原文，不得作为法律依据写入分配方案）。"
        )
    if missing_rate_days:
        warnings.append(
            f"有 {missing_rate_days} 天处于计息区间但未配置适用利率分段（或 LPR 缺数），该期间一般债务利息按 0 计算。"
        )
    if not claim.rate_segments:
        warnings.append("未配置任何利率分段，一般债务利息按 0 计算。")

    general_total = q2(q2(claim.fixed_interest) + sum((i.general_interest for i in intervals), ZERO))
    continuous_penalty_total = q2(q2(claim.continuous_penalty) + sum((i.continuous_penalty for i in intervals), ZERO))
    double_total = q2(sum((i.double_interest for i in intervals), ZERO))

    total_paid = q2(sum((p.amount for p in valid_payments), ZERO))
    unapplied_total = q2(sum((a.unapplied for a in applications), ZERO))
    if unapplied_total > ZERO:
        warnings.append("存在清偿金额超出全部债权的情形，超出部分未分配，请核实。")

    total_claim = q2(
        claim.principal
        + claim.court_costs
        + general_total
        + double_total
        + q2(claim.fixed_penalty)
        + continuous_penalty_total
    )

    result = ClaimResult(
        claim_id=claim.id,
        creditor=claim.creditor,
        case_id=case.id,
        case_no=case.case_no,
        principal_in=q2(claim.principal),
        court_costs_in=q2(claim.court_costs),
        fixed_interest_in=q2(claim.fixed_interest),
        general_interest=general_total,
        double_interest=double_total,
        total_claim=total_claim,
        total_paid=total_paid,
        outstanding_principal=q2(state["principal"]),
        outstanding_costs=q2(state["cost"]),
        outstanding_general_interest=q2(state["fixed_interest"] + state["general_interest"]),
        outstanding_double_interest=q2(state["double_interest"]),
        priority_type=claim.priority.type,
        priority_rank=claim.priority.rank,
        secured_amount=claim.priority.secured_amount,
        measure_date=case.measure_date,
        intervals=intervals,
        applications=applications,
        warnings=warnings,
        debtor=case.debtor,
        priority_asset_id=claim.priority.asset_id,
        priority_verified=bool(claim.priority.verified),
        priority_registered=claim.priority.registered,
        priority_registration_date=claim.priority.registration_date,
        priority_scope=claim.priority.scope,
        priority_subject=claim.priority.subject,
        priority_holder=claim.priority.holder,
        priority_third_party_security=bool(claim.priority.third_party_security),
        fixed_penalty_in=q2(claim.fixed_penalty),
        continuous_penalty_in=q2(claim.continuous_penalty),
        continuous_penalty=continuous_penalty_total,
        outstanding_fixed_penalty=q2(state["fixed_penalty"]),
        outstanding_continuous_penalty=q2(state["continuous_penalty"]),
        priority_overdue_unclaimed=bool(claim.priority.overdue_unclaimed),
    )

    # 内部一致性（仅作提示，不掩盖问题）
    expected = q2(total_claim - (total_paid - unapplied_total))
    if expected != result.total_outstanding:
        warnings.append(
            f"核算平衡校验差异：应有余额 {expected}，实际余额 {result.total_outstanding}，请核查舍入或输入。"
        )
    return result


def compute_case(
    case: Case,
    cutoff: date,
    lpr: LprTable,
    params: EngineParams | None = None,
) -> list[ClaimResult]:
    return [compute_claim(case, claim, cutoff, lpr, params) for claim in case.claims]


def compute_cases(
    cases: list[Case],
    cutoff: date,
    lpr: LprTable,
    params: EngineParams | None = None,
) -> list[ClaimResult]:
    results: list[ClaimResult] = []
    for case in cases:
        results.extend(compute_case(case, cutoff, lpr, params))
    return results
