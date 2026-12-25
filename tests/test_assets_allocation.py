"""第二阶段 P0 分配引擎测试：多标的物、多顺位、同顺位、剩余款项、共同/连带/保证责任。

对应任务书第九节测试要求：
1. 同一被执行人多起案件分配
2. 多个不同被执行人错误混合时阻断
3. 共同及连带责任关系的不同处理（含单独责任、保证责任）
4. 两个不同房产分别存在抵押权
5. 同一房产多个抵押权顺位
6. 同一标的物优先权不足额时的处理
7. 不同标的物处置款不得错误混入同一优先队列
8. 标的物剩余款项的归属
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.distribution import DistributionRequest, distribute
from app.core.interest import LprTable
from app.core.models import (
    AssetExpense,
    Case,
    Claim,
    EnforcementAsset,
    FundSource,
    LiabilityRelation,
    Priority,
    RateSegment,
)
from app.core.settlement import compute_cases

CUTOFF = date(2026, 1, 31)


def _rank(t: str) -> int:
    return {"home_buyer": 10, "construction": 20, "lien": 30, "mortgage": 40, "pledge": 40,
            "tax": 50, "labor": 55, "other": 90}.get(t, 100)


def _case(cid: str, creditor: str, debtor: str, principal: str, priority: Priority | None = None, case_no: str | None = None):
    case = Case(id=f"c-{cid}", case_no=case_no or f"（2026）执{cid}号", debtor=debtor, court="示例法院")
    case.claims.append(
        Claim(id=cid, creditor=creditor, principal=Decimal(principal), priority=priority or Priority())
    )
    return case


def _run(cases, request_amount, *, assets=None, relations=None, funds=None):
    results = compute_cases(cases, CUTOFF, LprTable([]))
    req = DistributionRequest(amount=Decimal(request_amount))
    return distribute(results, req, rank_of=_rank, assets=assets or [], relations=relations or [], pool_sources=funds or [])


def _mortgage(asset_id, cap, rank, **extra):
    base = dict(type="mortgage", asset_id=asset_id, secured_amount=Decimal(cap), rank=rank, registered=True, verified=True)
    base.update(extra)
    return Priority(**base)


def _assert_closed(out):
    rec = out.reconciliation
    assert Decimal(rec["delta"]) == 0, rec
    recomposed = sum(
        Decimal(rec[k]) for k in ("asset_expenses", "fee_deducted", "distributable", "held_remainder", "unknown_source_amount", "unattributed_total")
    )
    assert recomposed == Decimal(rec["gross_funds"]), rec
    assert out.allocated_total + out.unallocated == out.distributable
    assert out.allocated_total == sum((l.total for l in out.lines), Decimal("0"))


# ---------------------------------------------------------------- 1. 同一被执行人多起案件


def test_single_debtor_multiple_cases_proportional():
    cases = [
        _case("c1", "甲银行", "张三", "100000"),
        _case("c2", "乙公司", "张三", "60000"),
        _case("c3", "丙个人", "张三", "40000"),
    ]
    out = _run(cases, "50000")
    assert not out.asset_mode, "无标的物时保持原单池比例分配行为"
    paid = {l.creditor: l.ordinary_amount for l in out.lines}
    assert paid == {"甲银行": Decimal("25000.00"), "乙公司": Decimal("15000.00"), "丙个人": Decimal("10000.00")}
    assert out.unallocated == Decimal("0.00")
    assert out.allocated_total == Decimal("50000.00")


# ---------------------------------------------------------------- 4/5/7. 多标的物分别计算、各自抵押权


def _two_houses():
    a1 = EnforcementAsset(
        asset_id="A1", asset_name="房产1", asset_type="real_estate", debtor="张三",
        disposal_amount=Decimal("520000"), actual_received_amount=Decimal("505000"),
        expense_items=[AssetExpense("评估费", Decimal("5000"))],
        remainder_to_common=True, verified=True, status="received",
    )
    a2 = EnforcementAsset(
        asset_id="A2", asset_name="房产2", asset_type="real_estate", debtor="张三",
        actual_received_amount=Decimal("300000"), remainder_to_common=True, verified=True, status="received",
    )
    return a1, a2


def test_two_assets_each_with_own_mortgage_are_computed_separately():
    a1, a2 = _two_houses()
    cases = [
        _case("p1", "抵押银行A", "张三", "700000", _mortgage("A1", "350000", 1)),
        _case("p2", "抵押银行B", "张三", "400000", _mortgage("A1", "300000", 2)),
        _case("p3", "抵押银行C", "张三", "300000", _mortgage("A2", "500000", 1)),
        _case("o1", "普通债权人D", "张三", "800000"),
    ]
    out = _run(cases, "805000", assets=[a1, a2])
    paid = {l.creditor: l.priority_amount for l in out.lines}
    assert paid["抵押银行A"] == Decimal("350000.00")
    assert paid["抵押银行B"] == Decimal("150000.00"), "房产1 净额 50 万：第一顺位 35 万后第二顺位只能受偿 15 万"
    assert paid["抵押银行C"] == Decimal("300000.00"), "房产2 的抵押权只在房产2 的净处置款内受偿"
    assert all(l.ordinary_amount == Decimal("0.00") for l in out.lines), "两处房产净额均已被优先受偿用尽，普通债权无款可分"

    a1_res, a2_res = out.asset_results
    assert (a1_res.gross_received, a1_res.expense_total, a1_res.net_proceeds) == (Decimal("505000.00"), Decimal("5000.00"), Decimal("500000.00"))
    assert a1_res.priority_paid_total == Decimal("500000.00")
    assert a1_res.remainder == Decimal("0.00")
    assert a2_res.net_proceeds == Decimal("300000.00") and a2_res.remainder == Decimal("0.00")
    assert out.distributable == Decimal("800000.00") and out.allocated_total == Decimal("800000.00")
    assert out.unallocated == Decimal("0.00")
    _assert_closed(out)


def test_different_assets_never_share_a_priority_queue():
    """A1 未确认并入、无优先权；A2 上有抵押权：A2 的抵押权人不得从 A1 的处置款受偿，A1 款项也不得混入。"""
    a1 = EnforcementAsset(asset_id="A1", asset_name="房产1", debtor="张三", actual_received_amount=Decimal("100000"),
                          remainder_to_common=None, verified=True, status="received")
    a2 = EnforcementAsset(asset_id="A2", asset_name="房产2", debtor="张三", actual_received_amount=Decimal("50000"),
                          remainder_to_common=True, verified=True, status="received")
    cases = [
        _case("p1", "抵押银行A", "张三", "200000", _mortgage("A2", "200000", 1)),
        _case("o1", "普通债权人D", "张三", "800000"),
    ]
    out = _run(cases, "120000", assets=[a1, a2])
    paid = {l.creditor: l for l in out.lines}
    assert paid["抵押银行A"].priority_amount == Decimal("50000.00")
    assert paid["抵押银行A"].ordinary_amount == Decimal("0.00"), "A1 剩余款项未确认，不得用于普通分配"
    assert paid["普通债权人D"].total == Decimal("0.00")
    assert out.held_remainder == Decimal("100000.00")
    assert out.asset_results[0].remainder_destination == "held_unconfirmed"
    assert any(r.startswith("ASSET_REMAINDER_UNCONFIRMED") for r in out.blocked_reasons)
    assert out.distributable == Decimal("50000.00") and out.allocated_total == Decimal("50000.00")
    _assert_closed(out)


def test_priority_on_one_asset_not_paid_from_another_asset_even_when_short():
    a1 = EnforcementAsset(asset_id="A1", asset_name="房产1", debtor="张三", actual_received_amount=Decimal("10000"),
                          remainder_to_common=True, verified=True, status="received")
    a2 = EnforcementAsset(asset_id="A2", asset_name="房产2", debtor="张三", actual_received_amount=Decimal("200000"),
                          remainder_to_common=True, verified=True, status="received")
    cases = [
        _case("p1", "抵押权人A", "张三", "100000", _mortgage("A1", "100000", 1)),
        _case("o1", "普通债权人", "张三", "300000"),
    ]
    out = _run(cases, "210000", assets=[a1, a2])
    paid = {l.creditor: l for l in out.lines}
    # 抵押权人只能从 A1 的 1 万元受偿，不足部分作为普通债权参与 A1/A2 已确认并入的剩余款项分配
    assert paid["抵押权人A"].priority_amount == Decimal("10000.00")
    assert paid["抵押权人A"].priority_asset_id == "A1"
    pool_remainder = Decimal("0") + Decimal("200000")  # A1 用尽；A2 全部并入
    assert out.ordinary_pool == pool_remainder
    # 普通分配基数：抵押权人 A 剩余本金 9 万，普通债权人 30 万 → 比例 9:30
    total_ordinary = paid["抵押权人A"].ordinary_amount + paid["普通债权人"].ordinary_amount
    assert total_ordinary == pool_remainder
    assert abs(paid["抵押权人A"].ordinary_amount / total_ordinary - Decimal("90000") / Decimal("390000")) < Decimal("0.001")
    _assert_closed(out)


# ---------------------------------------------------------------- 5/6. 同一标的物多个抵押权顺位 / 同顺位不足额


def test_same_asset_multiple_mortgage_ranks():
    asset = EnforcementAsset(asset_id="A1", asset_name="厂房", debtor="张三", actual_received_amount=Decimal("500000"),
                             remainder_to_common=True, verified=True, status="received")
    cases = [
        _case("m2", "第二顺位银行", "张三", "200000", _mortgage("A1", "200000", 2)),
        _case("m1", "第一顺位银行", "张三", "350000", _mortgage("A1", "350000", 1)),
        _case("m3", "第三顺位银行", "张三", "150000", _mortgage("A1", "150000", 3)),
    ]
    out = _run(cases, "500000", assets=[asset])
    paid = {l.creditor: l.priority_amount for l in out.lines}
    assert paid["第一顺位银行"] == Decimal("350000.00")
    assert paid["第二顺位银行"] == Decimal("150000.00")
    assert paid["第三顺位银行"] == Decimal("0.00")
    rows = out.asset_results[0].priorities
    assert [r.priority_rank for r in rows] == [1, 2, 3]
    # 第二顺位未受偿的 5 万元转为普通债权；因标的物净额用尽，未再分配
    assert out.asset_results[0].remainder == Decimal("0.00")
    assert next(l for l in out.lines if l.creditor == "第二顺位银行").remaining_after == Decimal("50000.00")
    _assert_closed(out)


def test_same_rank_insufficient_is_pro_rata_and_capped():
    asset = EnforcementAsset(asset_id="A1", asset_name="商铺", debtor="张三", actual_received_amount=Decimal("100000"),
                             remainder_to_common=True, verified=True, status="received")
    cases = [
        _case("m1", "同顺位甲", "张三", "90000", _mortgage("A1", "80000", 1)),
        _case("m2", "同顺位乙", "张三", "70000", _mortgage("A1", "60000", 1)),
        _case("m3", "同顺位丙", "张三", "50000", _mortgage("A1", "10000", 1)),
    ]
    out = _run(cases, "100000", assets=[asset])
    paid = {l.creditor: l.priority_amount for l in out.lines}
    # 需求分别为 80000、60000、10000，共 150000 > 100000，按比例受偿
    assert sum(paid.values()) == Decimal("100000.00")
    assert paid["同顺位丙"] == Decimal("6666.67")
    assert abs(paid["同顺位甲"] - Decimal("53333.33")) <= Decimal("0.01")
    assert abs(paid["同顺位乙"] - Decimal("40000.00")) <= Decimal("0.01")
    for l in out.lines:
        assert l.priority_amount <= l.priority_cap, "同顺位分配不得超过各权利限额"
    assert out.asset_results[0].remainder == Decimal("0.00")
    assert out.allocated_total == Decimal("100000.00")
    _assert_closed(out)


def test_priority_cap_limits_payment_and_remainder_goes_to_confirmed_pool():
    asset = EnforcementAsset(asset_id="A1", asset_name="商铺", debtor="张三", actual_received_amount=Decimal("100000"),
                             remainder_to_common=True, verified=True, status="received")
    cases = [
        _case("m1", "抵押权人", "张三", "90000", _mortgage("A1", "40000", 1)),
        _case("o1", "普通债权人", "张三", "80000"),
    ]
    out = _run(cases, "100000", assets=[asset])
    paid = {l.creditor: l for l in out.lines}
    assert paid["抵押权人"].priority_amount == Decimal("40000.00")
    assert out.asset_results[0].remainder == Decimal("60000.00")
    assert out.pool_items[0].included is True
    # 普通分配：抵押权人剩余本金 5 万 + 普通债权人 8 万 = 13 万，池 6 万
    assert paid["抵押权人"].ordinary_amount + paid["普通债权人"].ordinary_amount == Decimal("60000.00")
    assert abs(paid["抵押权人"].ordinary_amount / Decimal("60000") - Decimal("50000") / Decimal("130000")) < Decimal("0.001")
    _assert_closed(out)


def test_priority_without_asset_or_cap_is_not_paid_and_blocks():
    a1 = EnforcementAsset(asset_id="A1", asset_name="房产1", debtor="张三", actual_received_amount=Decimal("100000"),
                          remainder_to_common=True, verified=True, status="received")
    cases = [
        _case("m1", "未关联标的物抵押权人", "张三", "50000", Priority(type="mortgage", secured_amount=Decimal("50000"), rank=1, registered=True)),
        _case("m2", "限额未知抵押权人", "张三", "50000", Priority(type="mortgage", asset_id="A1", secured_amount=None, rank=2, registered=True)),
        _case("o1", "普通债权人", "张三", "100000"),
    ]
    out = _run(cases, "100000", assets=[a1])
    paid = {l.creditor: l for l in out.lines}
    assert paid["未关联标的物抵押权人"].priority_amount == Decimal("0.00")
    assert paid["限额未知抵押权人"].priority_amount == Decimal("0.00")
    codes = {r.split(":")[0] for r in out.blocked_reasons}
    assert {"PRIORITY_ASSET_MISSING", "PRIORITY_NO_CAP"} <= codes
    # 两笔优先权未获优先受偿，100000 元进入普通分配（三人均为普通债权）
    assert out.ordinary_pool == Decimal("100000.00")
    assert out.allocated_total == Decimal("100000.00")
    _assert_closed(out)


# ---------------------------------------------------------------- 8. 标的物剩余款项归属


@pytest.mark.parametrize(
    "policy,expected_dest,expected_distributable,expected_paid,blocked",
    [
        (None, "held_unconfirmed", "0.00", "0.00", True),
        (False, "held_declined", "0.00", "0.00", False),
        (True, "common_pool", "100000.00", "80000.00", False),
    ],
)
def test_asset_remainder_policy(policy, expected_dest, expected_distributable, expected_paid, blocked):
    asset = EnforcementAsset(asset_id="A1", asset_name="房产", debtor="张三", actual_received_amount=Decimal("100000"),
                             remainder_to_common=policy, verified=True, status="received")
    cases = [_case("o1", "普通债权人", "张三", "80000")]
    out = _run(cases, "100000", assets=[asset])
    res = out.asset_results[0]
    assert res.remainder == Decimal("100000.00")
    assert res.remainder_destination == expected_dest
    assert out.distributable == Decimal(expected_distributable)
    assert out.lines[0].total == Decimal(expected_paid)
    has_blocker = any(r.startswith("ASSET_REMAINDER_UNCONFIRMED") for r in out.blocked_reasons)
    assert has_blocker is blocked
    if policy is True:
        assert out.unallocated == Decimal("20000.00")
    else:
        assert out.held_remainder == Decimal("100000.00") and out.unallocated == Decimal("0.00")
    _assert_closed(out)


def test_unknown_source_funds_excluded_and_blocked():
    a1 = EnforcementAsset(asset_id="A1", asset_name="房产", debtor="张三", actual_received_amount=Decimal("50000"),
                          remainder_to_common=True, verified=True, status="received")
    cases = [_case("o1", "普通债权人", "张三", "100000")]
    funds = [FundSource("F-unknown", "unknown", Decimal("30000"), note="来源不明")]
    out = _run(cases, "80000", assets=[a1], funds=funds)
    assert out.unknown_source_amount == Decimal("30000.00")
    assert out.distributable == Decimal("50000.00")
    assert out.allocated_total == Decimal("50000.00")
    assert out.lines[0].ordinary_amount == Decimal("50000.00"), "来源不明款项不得参与分配"
    assert any(r.startswith("FUND_SOURCE_UNKNOWN") for r in out.blocked_reasons)
    assert out.reconciliation["gross_funds"] == "80000.00"
    _assert_closed(out)


# ---------------------------------------------------------------- 2/3. 多被执行人与责任关系


def _two_debtor_cases():
    return [
        _case("x1", "债权人甲", "张三", "100000", case_no="（2026）执甲1号"),
        _case("x2", "债权人乙", "李四", "100000", case_no="（2026）执乙1号"),
    ]


def test_multiple_debtors_without_relation_blocked_and_no_merging():
    out = _run(
        _two_debtor_cases(), "50000",
        funds=[FundSource("F1", "common", Decimal("50000"), debtor="张三")],
    )
    assert out.asset_mode is True
    assert out.allocated_total == Decimal("0.00")
    assert out.distributable == Decimal("0.00")
    assert out.unattributed_total == Decimal("50000.00")
    assert any(r.startswith("MIXED_DEBTORS") for r in out.blocked_reasons)
    assert all(l.total == Decimal("0.00") for l in out.lines)
    _assert_closed(out)


def test_unverified_relation_does_not_merge():
    cases = _two_debtor_cases()
    rel = LiabilityRelation(id="L1", liability_type="joint_several", debtors=["张三", "李四"], verified=False)
    out = _run(cases, "50000", relations=[rel], funds=[FundSource("F1", "common", Decimal("50000"), debtor="张三")])
    assert out.allocated_total == Decimal("0.00") and out.unattributed_total == Decimal("50000.00")
    assert any(r.startswith("LIABILITY_UNVERIFIED") for r in out.blocked_reasons)
    _assert_closed(out)


def test_sole_liability_keeps_debtor_pools_separate():
    cases = _two_debtor_cases()
    rel = LiabilityRelation(id="L1", liability_type="sole", debtors=["张三", "李四"], basis="执甲1号、执乙1号", verified=True)
    out = _run(cases, "50000", relations=[rel], funds=[FundSource("F1", "common", Decimal("50000"), debtor="张三")])
    paid = {l.creditor: l.ordinary_amount for l in out.lines}
    # 款项归属张三 → 只清偿张三的债权人；李四的债权人不得参与
    assert paid["债权人甲"] == Decimal("50000.00")
    assert paid["债权人乙"] == Decimal("0.00")
    assert not any("MIXED_DEBTORS" in r for r in out.blocked_reasons)
    groups = {tuple(g.debtors): g for g in out.groups}
    assert groups[("张三",)].allocated == Decimal("50000.00")
    assert groups[("李四",)].allocated == Decimal("0.00")
    _assert_closed(out)


@pytest.mark.parametrize("rtype", ["joint", "joint_several"])
def test_joint_and_joint_several_merge_pools_and_claims(rtype):
    cases = _two_debtor_cases()
    rel = LiabilityRelation(id="L1", liability_type=rtype, debtors=["张三", "李四"], basis="（2026）民初1号", verified=True)
    out = _run(cases, "50000", relations=[rel], funds=[FundSource("F1", "common", Decimal("50000"), debtor="张三")])
    paid = {l.creditor: l.ordinary_amount for l in out.lines}
    assert paid["债权人甲"] == Decimal("25000.00")
    assert paid["债权人乙"] == Decimal("25000.00")
    assert out.allocated_total == Decimal("50000.00")
    assert len(out.groups) == 1 and set(out.groups[0].debtors) == {"张三", "李四"}
    assert out.blocked_reasons == []
    _assert_closed(out)


def test_guarantee_liability_limited_to_guarantee_amount():
    # 主债务人李四有案件；保证人王五名下有房产处置款 6 万；保证限额 4 万
    asset = EnforcementAsset(asset_id="G1", asset_name="保证人房产", debtor="王五", actual_received_amount=Decimal("60000"),
                             remainder_to_common=True, verified=True, status="received")
    cases = [_case("x1", "债权人乙", "李四", "100000", case_no="（2026）执乙1号")]
    rel = LiabilityRelation(
        id="L1", liability_type="guarantee", debtors=["王五"], principal_debtor="李四",
        basis="（2026）民初1号", limit_amount=Decimal("40000"), verified=True,
    )
    out = _run(cases, "60000", assets=[asset], relations=[rel])
    paid = {l.creditor: l.ordinary_amount for l in out.lines}
    assert paid["债权人乙"] == Decimal("40000.00"), "保证人财产仅在 4 万元保证限额内归入主债务人组受偿"
    assert out.held_remainder == Decimal("20000.00"), "超出保证限额的 2 万元不参与本次分配"
    assert out.allocated_total == Decimal("40000.00")
    assert out.unattributed_total == Decimal("0.00")
    _assert_closed(out)


def test_guarantee_without_limit_or_with_guarantor_own_case_blocked():
    cases = [
        _case("x1", "债权人乙", "李四", "100000"),
        _case("x2", "保证人自己的债权人", "王五", "50000"),
    ]
    rel = LiabilityRelation(id="L1", liability_type="guarantee", debtors=["王五"], principal_debtor="李四",
                            basis="（2026）民初1号", limit_amount=Decimal("40000"), verified=True)
    out = _run(cases, "50000", relations=[rel], funds=[FundSource("F1", "common", Decimal("50000"), debtor="王五")])
    assert out.allocated_total == Decimal("0.00")
    codes = {r.split(":")[0] for r in out.blocked_reasons}
    assert "LIABILITY_GUARANTEE_MIXED" in codes or "LIABILITY_UNCOVERED" in codes
    _assert_closed(out)


def test_uncovered_debtor_blocks_merging():
    cases = _two_debtor_cases() + [_case("x3", "债权人丙", "王五", "30000")]
    rel = LiabilityRelation(id="L1", liability_type="joint_several", debtors=["张三", "李四"], basis="（2026）民初1号", verified=True)
    out = _run(cases, "50000", relations=[rel], funds=[FundSource("F1", "common", Decimal("50000"), debtor="张三")])
    assert any(r.startswith("LIABILITY_UNCOVERED") for r in out.blocked_reasons)
    assert out.allocated_total == Decimal("0.00")
    _assert_closed(out)


def test_fee_deduction_in_asset_mode_keeps_closure():
    a1 = EnforcementAsset(asset_id="A1", asset_name="房产", debtor="张三", actual_received_amount=Decimal("100000"),
                          remainder_to_common=True, verified=True, status="received")
    cases = [_case("o1", "普通债权人", "张三", "200000")]
    results = compute_cases(cases, CUTOFF, LprTable([]))
    req = DistributionRequest(amount=Decimal("100000"), execution_fee=Decimal("500"), court_costs=Decimal("300"))
    out = distribute(results, req, rank_of=_rank, assets=[a1])
    assert out.distributable == Decimal("99200.00")
    assert out.allocated_total == Decimal("99200.00")
    assert out.unallocated == Decimal("0.00")
    assert out.reconciliation["fee_deducted"] == "800.00"
    _assert_closed(out)


def test_asset_expenses_and_received_mismatch_flags():
    a1 = EnforcementAsset(asset_id="A1", asset_name="房产", debtor="张三", actual_received_amount=Decimal("3000"),
                          expense_items=[AssetExpense("评估费", Decimal("5000"))], remainder_to_common=True, verified=True)
    cases = [_case("o1", "普通债权人", "张三", "80000")]
    out = _run(cases, "3000", assets=[a1])
    assert out.asset_results[0].net_proceeds == Decimal("0.00")
    assert any(r.startswith("ASSET_EXPENSE_OVER") for r in out.blocked_reasons)
    _assert_closed(out)
