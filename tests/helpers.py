"""测试辅助构造器。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.core.models import (
    Case,
    Claim,
    Payment,
    Priority,
    RateSegment,
    DEBTOR_NATURAL,
)
from app.core.settlement import ClaimResult


def confirm_all_rules(controller, actor: str = "测试复核人", note: str = "已逐项核对") -> int:
    """把当前所有适用规则的必要确认事项逐项确认（带确认人/说明，走正式留痕接口）。"""
    done = 0
    for _ in range(4):
        rows = [r for r in controller.rule_tasks() if r.get("status") == "applicable"]
        if not rows:
            break
        for row in rows:
            for item in row["items"]:
                if not item["confirmed"]:
                    controller.confirm(row["rule_id"], item["item"], True, actor=actor, note=note)
                    done += 1
    return done


def complete_formal_review(controller, *, actor: str = "测试复核人", note: str = "已核对判决主文与清偿依据") -> str:
    """完成正式导出前的全部人工复核动作：核实资金来源 → 核实关键事实 → 确认适用规则 → 复核签署。"""
    controller.set_key_fact("bankruptcy_accepted", "no")
    controller.set_key_fact("cross_criminal", "no")
    if getattr(controller, "needs_common_fund_verification", None) and controller.needs_common_fund_verification():
        controller.verify_common_fund(actor, note="已核对银行到账凭证")
    confirm_all_rules(controller, actor)
    return controller.confirm_review(actor, note)


def seg(start: str, end: str | None = None, rate: str | None = None, lpr_mult: str | None = None):
    return RateSegment(
        start=date.fromisoformat(start),
        end=date.fromisoformat(end) if end else None,
        annual_rate=Decimal(rate) if rate else None,
        lpr_multiple=Decimal(lpr_mult) if lpr_mult else None,
    )


def pay(day: str, amount: str, kind: str = "voluntary"):
    return Payment(date=date.fromisoformat(day), amount=Decimal(amount), kind=kind)


def claim(
    cid: str = "CL-1",
    creditor: str = "张三",
    principal: str = "0",
    costs: str = "0",
    fixed_interest: str = "0",
    segments: list | None = None,
    interest_start: str | None = None,
    payments: list | None = None,
    priority: Priority | None = None,
    interest_base_fixed: bool = False,
) -> Claim:
    return Claim(
        id=cid,
        creditor=creditor,
        principal=Decimal(principal),
        court_costs=Decimal(costs),
        fixed_interest=Decimal(fixed_interest),
        rate_segments=segments or [],
        interest_start=date.fromisoformat(interest_start) if interest_start else None,
        payments=payments or [],
        priority=priority or Priority(),
        interest_base_fixed=interest_base_fixed,
    )


def case(
    cid: str = "C-1",
    case_no: str = "（2024）执1号",
    debtor_type: str = DEBTOR_NATURAL,
    expiry: str | None = None,
    effective: str | None = None,
    perform_days: int = 0,
    measure: str | None = None,
    claims: list | None = None,
    execution_fee: str = "0",
    judgment_no: str = "",
) -> Case:
    return Case(
        id=cid,
        case_no=case_no,
        debtor="李四",
        debtor_type=debtor_type,
        judgment_no=judgment_no,
        effective_date=date.fromisoformat(effective) if effective else None,
        perform_days=perform_days,
        expiry_date=date.fromisoformat(expiry) if expiry else None,
        measure_date=date.fromisoformat(measure) if measure else None,
        execution_fee=Decimal(execution_fee),
        claims=claims or [],
    )


def claim_result(
    cid: str,
    creditor: str,
    remaining: str,
    priority: str = "none",
    secured: str | None = None,
    measure: str | None = None,
    case_no: str = "（2024）执1号",
) -> ClaimResult:
    amount = Decimal(remaining)
    return ClaimResult(
        claim_id=cid,
        creditor=creditor,
        case_id="C-" + cid,
        case_no=case_no,
        principal_in=amount,
        court_costs_in=Decimal("0"),
        fixed_interest_in=Decimal("0"),
        general_interest=Decimal("0"),
        double_interest=Decimal("0"),
        total_claim=amount,
        total_paid=Decimal("0"),
        outstanding_principal=amount,
        outstanding_costs=Decimal("0"),
        outstanding_general_interest=Decimal("0"),
        outstanding_double_interest=Decimal("0"),
        priority_type=priority,
        secured_amount=Decimal(secured) if secured else None,
        measure_date=date.fromisoformat(measure) if measure else None,
    )
