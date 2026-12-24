"""测试辅助构造器。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.core.models import (
    Asset,
    Case,
    Claim,
    Payment,
    Priority,
    RateSegment,
    DEBTOR_NATURAL,
)
from app.core.settlement import ClaimResult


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
    installments: list | None = None,
    exclusions: list | None = None,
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
        installments=installments or [],
        double_exclusions=exclusions or [],
        priority=priority or Priority(),
        interest_base_fixed=interest_base_fixed,
    )


def installment(due: str, amount: str, note: str = ""):
    from app.core.models import Installment

    return Installment(due_date=date.fromisoformat(due), amount=Decimal(amount), note=note)


def exclusion(start: str, end: str | None = None, kind: str = "other", review: str = "confirmed"):
    from app.core.models import DoubleInterestExclusion

    return DoubleInterestExclusion(
        start=date.fromisoformat(start),
        end=date.fromisoformat(end) if end else None,
        exclusion_type=kind,
        review_status=review,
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
    assets: list | None = None,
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
        assets=assets or [],
    )


def asset(
    aid: str = "AST-1",
    name: str = "标的物",
    asset_type: str = "house",
    appraisal: str | None = None,
    disposal: str | None = None,
    disposal_date: str | None = None,
) -> Asset:
    return Asset(
        asset_id=aid,
        asset_name=name,
        asset_type=asset_type,
        appraisal_value=Decimal(appraisal) if appraisal else None,
        disposal_amount=Decimal(disposal) if disposal else None,
        disposal_date=date.fromisoformat(disposal_date) if disposal_date else None,
    )


def priority(
    ptype: str = "mortgage",
    secured: str | None = None,
    asset_id: str = "",
    rank: int | None = None,
    review: str = "confirmed",
) -> Priority:
    return Priority(
        type=ptype,
        secured_amount=Decimal(secured) if secured else None,
        asset_id=asset_id,
        rank=rank,
        review_status=review,
    )


def claim_result(
    cid: str,
    creditor: str,
    remaining: str,
    priority: str = "none",
    secured: str | None = None,
    measure: str | None = None,
    case_no: str = "（2024）执1号",
    asset_id: str = "",
    review: str = "confirmed",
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
        asset_id=asset_id,
        priority_review_status=review,
        measure_date=date.fromisoformat(measure) if measure else None,
    )
