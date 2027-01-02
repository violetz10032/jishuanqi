"""P1-1 清偿抵充顺序验收与回归测试。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.core.interest import LprTable
from app.core.settlement import (
    ALLOCATION_ORDER_OPTIONS,
    EngineParams,
    compute_claim,
)
from app.rules.engine import RuleSet
from app.service import params_from_settings

from helpers import case, claim, pay


def _run_with_order(order_str: str):
    c = case(expiry=None)
    cl = claim(
        principal="10000",
        fixed_interest="2000",
        payments=[pay("2025-01-10", "5000", "voluntary")],
    )
    params = params_from_settings({"allocation_order": order_str})
    return compute_claim(c, cl, date(2025, 1, 31), LprTable([]), params)


def test_p1_1_three_required_orders_match_acceptance_values():
    """验收：本金 10000、固定利息 2000、清偿 5000。"""
    # 1) 先本后息 → 剩本金 5000.00、利息 2000.00
    r_p_first = _run_with_order("cost,principal,general_interest,double_interest")
    assert r_p_first.outstanding_principal == Decimal("5000.00")
    assert r_p_first.outstanding_general_interest == Decimal("2000.00")

    # 2) 默认顺序 → 剩本金 7000.00、利息 0.00
    r_default = _run_with_order("cost,general_interest,principal,double_interest")
    assert r_default.outstanding_principal == Decimal("7000.00")
    assert r_default.outstanding_general_interest == Decimal("0.00")

    # 3) 本息并还 → 剩本金 5833.33、利息 1166.67
    r_combined = _run_with_order("cost,principal_and_interest,double_interest")
    assert r_combined.outstanding_principal == Decimal("5833.33")
    assert r_combined.outstanding_general_interest == Decimal("1166.67")
    app = r_combined.applications[0]
    assert app.to_general_interest == Decimal("833.33")
    assert app.to_principal == Decimal("4166.67")
    assert app.to_general_interest + app.to_principal == Decimal("5000.00")


def test_p1_1_legacy_options_preserved_and_r07_updated():
    keys = [k for k, _ in ALLOCATION_ORDER_OPTIONS]
    assert "principal,cost,general_interest,double_interest" in keys
    assert "cost,general_interest,double_interest,principal" in keys
    assert "cost,principal,general_interest,double_interest" in keys
    assert "cost,principal_and_interest,double_interest" in keys
    for k in keys:
        p = params_from_settings({"allocation_order": k})
        assert EngineParams.from_dict(p.to_dict()).allocation_order == p.allocation_order

    r07 = RuleSet.load().rule("R-07")
    assert r07 is not None
    assert r07.version == "1.1.0"
    assert "分歧" in r07.notes
    assert "办案口径" in r07.notes
    assert any("逐案确认" in m or "分歧" in m for m in r07.manual_confirm)


def test_p1_1_combined_order_handles_full_payoff_and_overflow():
    c = case(expiry=None)
    cl = claim(
        principal="10000",
        fixed_interest="2000",
        payments=[pay("2025-01-10", "13000", "voluntary")],
    )
    params = params_from_settings({"allocation_order": "cost,principal_and_interest,double_interest"})
    r = compute_claim(c, cl, date(2025, 1, 31), LprTable([]), params)
    assert r.outstanding_principal == Decimal("0.00")
    assert r.outstanding_general_interest == Decimal("0.00")
    assert r.applications[0].to_principal == Decimal("10000.00")
    assert r.applications[0].to_general_interest == Decimal("2000.00")
    assert r.applications[0].unapplied == Decimal("1000.00")
