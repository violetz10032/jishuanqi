"""优先权与执行标的物关联测试（任务书第四部分）。

覆盖场景：
A. 两项抵押权对应同一房产 → 同物同顺位按比例；
B. 两项抵押权对应不同房产 → 各物只在自身变价款内受偿，不跨物混排；
C. 同一房产存在抵押权与建设工程价款优先受偿权 → 同物内按法定顺位；
另含未归属标的物、标的物不存在、优先权超出变价款等复核阻断/披露项，
以及两种排版（batch / per_asset）金额一致、快照留痕。
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from app.core.distribution import MODE_PROPORTIONAL, DistributionRequest, distribute
from app.core.interest import LprTable
from app.core.models import ASSET_TYPE_LABELS, Case, Priority
from app.core.review import LEVEL_ERROR, LEVEL_WARNING, run_review
from app.export.plan_content import _asset_priority_rows, build_plan_blocks, detail_rows
from app.rules.engine import RuleSet
from app.service import run_workflow

from helpers import asset, case, claim, claim_result, priority

RANKS = {
    "home_buyer": 10,
    "construction": 20,
    "lien": 30,
    "mortgage": 40,
    "pledge": 40,
    "tax": 50,
    "labor": 55,
    "other": 90,
    "none": 100,
}


def _rank(ptype: str) -> int:
    return int(RANKS.get(ptype, 100))


# ---------------- 场景 A：同一房产两项抵押 ----------------
def test_scenario_a_two_mortgages_on_same_asset_pro_rata():
    assets = [asset("AST-1", "某小区3-101", disposal="100000")]
    results = [
        claim_result("m1", "银行A", "80000", priority="mortgage", secured="80000", asset_id="AST-1"),
        claim_result("m2", "银行B", "60000", priority="mortgage", secured="60000", asset_id="AST-1"),
    ]
    req = DistributionRequest(amount=Decimal("100000"), rank_map=RANKS)
    out = distribute(results, req, rank_of=_rank, assets=assets)

    paid = {l.claim_id: l.priority_amount for l in out.lines}
    assert paid == {"m1": Decimal("57142.86"), "m2": Decimal("42857.14")}
    assert out.allocated_total == Decimal("100000.00")
    assert out.unallocated == Decimal("0.00")
    assert {l.asset_id for l in out.lines} == {"AST-1"}
    assert {l.asset_name for l in out.lines} == {"某小区3-101"}


# ---------------- 场景 B：不同房产各自受偿 ----------------
def test_scenario_b_mortgages_on_different_assets_do_not_mix():
    assets = [
        asset("AST-1", "房产", disposal="20000"),
        asset("AST-2", "车辆", asset_type="vehicle", disposal="40000"),
    ]
    results = [
        claim_result("m1", "银行A", "50000", priority="mortgage", secured="50000", asset_id="AST-1"),
        claim_result("m2", "银行B", "50000", priority="mortgage", secured="50000", asset_id="AST-2"),
    ]
    req = DistributionRequest(amount=Decimal("50000"), rank_map=RANKS)
    out = distribute(results, req, rank_of=_rank, assets=assets)

    paid = {l.claim_id: l.priority_amount for l in out.lines}
    # 房产变价仅 2 万元，抵押权人 A 只能就本物受偿，不得占用车辆变价款
    assert paid["m1"] == Decimal("20000.00")
    assert paid["m2"] == Decimal("30000.00")
    assert out.allocated_total == Decimal("50000.00")
    assert any("上限" in w for w in out.warnings)


def test_scenario_b_asset_groups_are_independent_tiers():
    """两个标的物的优先权分别成组，顺位只在本组内比较。"""
    assets = [
        asset("AST-1", "房产", disposal="100000"),
        asset("AST-2", "车辆", asset_type="vehicle", disposal="100000"),
    ]
    results = [
        claim_result("m1", "银行A", "30000", priority="mortgage", secured="30000", asset_id="AST-1"),
        claim_result("m2", "银行B", "30000", priority="mortgage", secured="30000", asset_id="AST-2"),
    ]
    req = DistributionRequest(amount=Decimal("60000"), rank_map=RANKS)
    out = distribute(results, req, rank_of=_rank, assets=assets)

    assert [t.asset_id for t in out.tiers] == ["AST-1", "AST-2"]
    assert [t.paid_total for t in out.tiers] == [Decimal("30000.00"), Decimal("30000.00")]
    assert out.allocated_total == Decimal("60000.00")


# ---------------- 场景 C：同一房产 抵押权 + 建设工程价款 ----------------
def test_scenario_c_construction_priority_before_mortgage_on_same_asset():
    assets = [asset("AST-1", "在建工程", disposal="100000")]
    results = [
        claim_result("m", "银行", "80000", priority="mortgage", secured="80000", asset_id="AST-1"),
        claim_result("k", "施工单位", "60000", priority="construction", secured="60000", asset_id="AST-1"),
    ]
    req = DistributionRequest(amount=Decimal("100000"), rank_map=RANKS)
    out = distribute(results, req, rank_of=_rank, assets=assets)

    paid = {l.claim_id: l.priority_amount for l in out.lines}
    assert paid["k"] == Decimal("60000.00")
    assert paid["m"] == Decimal("40000.00")
    assert out.allocated_total == Decimal("100000.00")


# ---------------- 归属缺失与错误指向 ----------------
def test_unassigned_priority_is_blocking():
    assets = [asset("AST-1", "房产", disposal="100000")]
    results = [claim_result("m", "银行", "50000", priority="mortgage", secured="50000")]
    report = run_review(results, assets=assets)
    assert any(i.code == "PRIORITY_NO_ASSET" and i.level == LEVEL_ERROR for i in report.items)
    assert report.passed is False


def test_unknown_asset_reference_is_blocking():
    assets = [asset("AST-1", "房产", disposal="100000")]
    results = [
        claim_result("m", "银行", "50000", priority="mortgage", secured="50000", asset_id="AST-9")
    ]
    report = run_review(results, assets=assets)
    assert any(i.code == "PRIORITY_ASSET_UNKNOWN" and i.level == LEVEL_ERROR for i in report.items)


def test_priority_over_asset_value_is_disclosed():
    assets = [asset("AST-1", "房产", disposal="50000")]
    results = [
        claim_result("m", "银行", "90000", priority="mortgage", secured="90000", asset_id="AST-1")
    ]
    report = run_review(results, assets=assets)
    assert any(i.code == "PRIORITY_OVER_ASSET" and i.level == LEVEL_WARNING for i in report.items)


def test_priority_review_pending_is_disclosed():
    assets = [asset("AST-1", "房产", disposal="100000")]
    results = [
        claim_result("m", "银行", "50000", priority="mortgage", secured="50000", asset_id="AST-1", review="pending")
    ]
    report = run_review(results, assets=assets)
    assert any(i.code == "PRIORITY_REVIEW_PENDING" and i.level == LEVEL_WARNING for i in report.items)


def test_rejected_priority_blocks_formal_export():
    assets = [asset("AST-1", "房产", disposal="100000")]
    results = [
        claim_result("m", "银行", "50000", priority="mortgage", secured="50000", asset_id="AST-1", review="rejected")
    ]
    report = run_review(results, assets=assets)
    assert any(i.code == "PRIORITY_REVIEW_REJECTED" and i.level == LEVEL_ERROR for i in report.items)


def test_unassigned_priority_keeps_group_and_never_silently_drops():
    assets = [asset("AST-1", "房产", disposal="100000")]
    results = [
        claim_result("m1", "银行A", "30000", priority="mortgage", secured="30000", asset_id="AST-1"),
        claim_result("m2", "银行B", "30000", priority="mortgage", secured="30000"),
    ]
    req = DistributionRequest(amount=Decimal("60000"), rank_map=RANKS)
    out = distribute(results, req, rank_of=_rank, assets=assets)
    assert out.allocated_total == Decimal("60000.00")
    paid = {l.claim_id: l.priority_amount for l in out.lines}
    assert paid["m1"] == Decimal("30000.00")
    assert paid["m2"] == Decimal("30000.00")


# ---------------- 快照与两种排版的一致性 ----------------
def _build_workflow(layout: str = "batch"):
    assets = [asset("AST-1", "某小区3-101", disposal="300000", disposal_date="2026-06-01")]
    cases = [
        case(
            cid="c1",
            case_no="（2026）执1号",
            claims=[
                claim(
                    cid="k1",
                    creditor="甲银行",
                    principal="100000",
                    priority=priority("mortgage", "150000", asset_id="AST-1"),
                )
            ],
            assets=assets,
        ),
        case(cid="c2", case_no="（2026）执2号", claims=[claim(cid="k2", creditor="乙公司", principal="200000")]),
    ]
    req = DistributionRequest(amount=Decimal("150000"), mode=MODE_PROPORTIONAL, rank_map=dict(RANKS))
    return run_workflow(
        cases=cases,
        cutoff=date(2026, 11, 30),
        lpr=LprTable([]),
        rule_set=RuleSet.load(),
        request=req,
        export_state="draft",
        asset_layout=layout,
    )


def test_snapshot_records_assets_and_layout():
    wf = _build_workflow("per_asset")
    snap = wf.snapshot
    assert snap["asset_layout"] == "per_asset"
    assert snap["asset_layout_label"] == "按执行标的物分表"
    assert [a["asset_id"] for a in snap["assets"]] == ["AST-1"]
    line = next(l for l in snap["distribution"]["lines"] if l["claim_id"] == "k1")
    assert line["asset_id"] == "AST-1"
    assert line["asset_name"] == "某小区3-101"


def test_both_layouts_produce_identical_amounts():
    batch = _build_workflow("batch")
    per_asset = _build_workflow("per_asset")

    def amounts(wf):
        return {
            l.claim_id: (l.total, l.priority_amount, l.ordinary_amount, l.remaining_after)
            for l in wf.distribution.lines
        }

    assert amounts(batch) == amounts(per_asset)
    assert batch.distribution.allocated_total == per_asset.distribution.allocated_total
    assert batch.snapshot["totals"] == per_asset.snapshot["totals"]
    assert batch.snapshot["settle_ratio"] == per_asset.snapshot["settle_ratio"]


def test_per_asset_table_matches_batch_total():
    wf = _build_workflow("per_asset")
    snap = wf.snapshot
    rows = detail_rows(snap)
    total_paid = sum((r["amount"] for r in rows), Decimal("0"))
    assert total_paid == Decimal(snap["distribution"]["allocated_total"]) == Decimal("150000.00")

    asset_rows = _asset_priority_rows(snap, "AST-1")
    asset_paid = sum((r["amount"] for r in asset_rows), Decimal("0"))
    assert asset_paid == Decimal("100000.00")
    assert asset_paid <= total_paid


def test_per_asset_layout_renders_asset_section():
    batch_blocks = build_plan_blocks(_build_workflow("batch").snapshot, debtor="李四")
    asset_blocks = build_plan_blocks(_build_workflow("per_asset").snapshot, debtor="李四")
    batch_text = "\n".join(b.get("text", "") for b in batch_blocks)
    asset_text = "\n".join(b.get("text", "") for b in asset_blocks)
    assert "标的物：某小区3-101" in asset_text
    assert "标的物：某小区3-101" not in batch_text
    assert "本案执行标的物共1项" in batch_text  # 标的物情况仍披露


def test_assets_and_priority_roundtrip_through_dict():
    assets = [asset("AST-1", "房产", appraisal="280000", disposal="300000", disposal_date="2026-06-01")]
    p = Priority(
        type="mortgage",
        secured_amount=Decimal("150000"),
        asset_id="AST-1",
        scope="本金及利息",
        legal_basis="《民法典》第394条",
        evidence_reference="他项权证 001",
        review_status="confirmed",
    )
    c = case(cid="c1", claims=[claim(cid="k1", priority=p)], assets=assets)
    restored = Case.from_dict(json.loads(json.dumps(c.to_dict(), ensure_ascii=False)))

    assert restored.assets[0].asset_id == "AST-1"
    assert restored.assets[0].disposal_amount == Decimal("300000")
    assert restored.assets[0].type_label == ASSET_TYPE_LABELS["house"]
    assert restored.claims[0].priority.asset_id == "AST-1"
    assert restored.claims[0].priority.review_status == "confirmed"
    assert restored.claims[0].priority.scope == "本金及利息"
