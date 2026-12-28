"""多标的物 / 多被执行人分配引擎（asset mode）。

与旧「单池 + 全局优先队列」的差异（本阶段 P0 要求）：

1. 每个执行标的物（EnforcementAsset）单独计算：实际到账 → 扣除标的物层面费用 →
   净处置款 → 该标的物上各顺位优先权依次受偿（同顺位不足时按比例）→ 剩余款项。
2. 优先权只能通过 ``Priority.asset_id`` 关联到具体标的物；未关联、关联不到、
   限额未填、顺位未填的优先权不会获得优先受偿，并记录阻断原因（blocked_reasons）。
3. 标的物剩余款项只有在人工明确确认「并入普通分配」（remainder_to_common=True）时
   才进入共同分配资金池；未确认（None）暂不分配并阻断；明确否定（False）暂不分配但不阻断。
4. 来源/归属不明的执行款不进入任何分配池，计入 unknown_source_amount 并阻断。
5. 多被执行人案件按「责任关系」分组：
   - 只有经人工核对确认的共同责任 / 连带责任才合并为一个资金组；
   - 单独责任各自成组，资金不得互相混同；
   - 保证责任在责任限额内将保证人财产归入主债务人组，超出部分不分配；
   - 责任关系未确认 / 类型不明 / 主体对不上时，全部资金滞留（unattributed_total），
     不产生任何跨被执行人分配结果，并阻断正式导出。
6. 任何情况下金额闭合：gross_funds = 标的物费用 + 执行费 + 已分配 + 未分配 +
   暂不分配余额 + 来源不明款项 + 归属未定滞留款（其中 可分配 = 已分配 + 未分配）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Callable

from .distribution import (
    BASIS_LABELS,
    BASIS_MONEY_DEBT,
    BASIS_PRINCIPAL,
    MODE_CUSTOM,
    MODE_PROPORTIONAL,
    MODE_SEQUENTIAL,
    ORDINARY_RANK,
    AllocationLine,
    AssetAllocation,
    DistributionRequest,
    DistributionResult,
    GroupAllocation,
    PoolItem,
    PriorityPayment,
    _apply_tie_break,
)
from .models import (
    ASSET_OWNER_CO_OWNED,
    ASSET_OWNER_THIRD_PARTY,
    ASSET_OWNER_UNKNOWN,
    FUND_SOURCE_ASSET,
    FUND_SOURCE_COMMON,
    FUND_SOURCE_UNKNOWN,
    LIABILITY_GUARANTEE,
    LIABILITY_JOINT,
    LIABILITY_JOINT_SEVERAL,
    LIABILITY_SOLE,
    LIABILITY_UNKNOWN,
    EnforcementAsset,
    FundSource,
    LiabilityRelation,
)
from .money import ZERO, D, q2
from .settlement import ClaimResult


class _DSU:
    """并查集：仅用于把经确认的共同/连带责任主体归入同一资金组。"""

    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def add(self, x: str) -> None:
        self.parent.setdefault(x, x)

    def find(self, x: str) -> str:
        self.add(x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _as_asset(obj: Any) -> EnforcementAsset:
    return obj if isinstance(obj, EnforcementAsset) else EnforcementAsset.from_dict(obj)


def _as_relation(obj: Any) -> LiabilityRelation:
    return obj if isinstance(obj, LiabilityRelation) else LiabilityRelation.from_dict(obj)


def _as_fund(obj: Any) -> FundSource:
    return obj if isinstance(obj, FundSource) else FundSource.from_dict(obj)


def _principal_after_priority(r: ClaimResult, paid: Decimal) -> Decimal:
    """按清偿抵充顺序（费用→一般利息→本金→加倍利息）推算优先受偿后剩余本金。

    优先受偿款先从费用、一般利息冲抵，再冲抵本金；这样普通分配按本金比例时
    不会把已被优先受偿吃掉的本金再次计入基数。
    """
    left = q2(paid)
    costs = q2(r.outstanding_costs)
    general = q2(r.outstanding_general_interest)
    principal = q2(r.outstanding_principal)
    if left <= ZERO:
        return principal
    take = min(costs, left)
    left = q2(left - take)
    take = min(general, left)
    left = q2(left - take)
    take = min(principal, left)
    return q2(principal - take)


def _rank_of(r: ClaimResult, rank_of: Callable[[str], int]) -> int:
    if r.priority_rank is not None:
        return int(r.priority_rank)
    return int(rank_of(r.priority_type))


def _debtors_linked_for_asset(
    asset_debtor: str,
    claim_debtor: str,
    asset_id: str,
    relations: list[LiabilityRelation],
) -> bool:
    """检查不同被执行人之间是否存在经人工核对确认、且覆盖该标的物的共同/连带/保证责任关系。"""
    ad = (asset_debtor or "").strip()
    cd = (claim_debtor or "").strip()
    if not ad or not cd:
        return False
    if ad == cd:
        return True
    for rel in relations:
        if not rel.verified:
            continue
        if rel.asset_ids and asset_id not in rel.asset_ids:
            continue
        if rel.liability_type in (LIABILITY_JOINT, LIABILITY_JOINT_SEVERAL):
            if ad in rel.debtors and cd in rel.debtors:
                return True
        elif rel.liability_type == LIABILITY_GUARANTEE:
            if ad in rel.debtors and rel.principal_debtor == cd and rel.limit_amount is not None:
                return True
    return False


def distribute_with_assets(
    results: list[ClaimResult],
    request: DistributionRequest,
    *,
    rank_of: Callable[[str], int] | None = None,
    assets: list | None = None,
    relations: list | None = None,
    pool_sources: list | None = None,
) -> DistributionResult:
    rank_of = rank_of or (lambda t: int(request.rank_map.get(t, ORDINARY_RANK)))
    asset_list = [_as_asset(a) for a in (assets or [])]
    relation_list = [_as_relation(r) for r in (relations or [])]
    source_list = [_as_fund(s) for s in (pool_sources or [])]

    warnings: list[str] = []
    trace: list[str] = []
    blocked: list[str] = []

    asset_map: dict[str, EnforcementAsset] = {}
    for a in asset_list:
        if a.asset_id in asset_map:
            warnings.append(f"标的物编号 {a.asset_id} 重复出现，后一条已忽略，请核对。")
            continue
        asset_map[a.asset_id] = a
    asset_list = list(asset_map.values())

    remaining: dict[str, Decimal] = {r.claim_id: q2(r.total_outstanding) for r in results}
    priority_paid: dict[str, Decimal] = {r.claim_id: ZERO for r in results}
    ordinary_paid: dict[str, Decimal] = {r.claim_id: ZERO for r in results}
    reserved_by_claim: dict[str, Decimal] = {r.claim_id: ZERO for r in results}
    overdue_map: dict[str, bool] = {
        r.claim_id: bool(r.is_priority and getattr(r, "priority_overdue_unclaimed", False))
        for r in results
    }

    case_debtors_by_id: dict[str, str] = {}
    case_debtors_by_no: dict[str, str] = {}
    for r in results:
        d = (r.debtor or "").strip()
        if r.case_id:
            case_debtors_by_id[r.case_id] = d
        if r.case_no:
            case_debtors_by_no[r.case_no] = d

    # ---------------- 0. 优先权与标的物的关联校验 ----------------
    for r in results:
        if not r.is_priority:
            continue
        if not r.priority_asset_id:
            blocked.append(
                f"PRIORITY_ASSET_MISSING: {r.case_no} / {r.creditor} 的优先权未关联执行标的物，未获得优先受偿"
            )
        elif r.priority_asset_id not in asset_map:
            blocked.append(
                f"PRIORITY_ASSET_NOT_FOUND: {r.case_no} / {r.creditor} 的优先权指向的标的物 "
                f"{r.priority_asset_id} 不在本次任务中，未获得优先受偿"
            )
        if r.secured_amount is None:
            blocked.append(
                f"PRIORITY_NO_CAP: {r.case_no} / {r.creditor} 的优先受偿限额未填写，本次不计算优先受偿"
            )
        elif r.priority_asset_id in asset_map and r.priority_rank is None:
            blocked.append(
                f"PRIORITY_RANK_MISSING: {r.case_no} / {r.creditor} 在标的物 "
                f"{asset_map[r.priority_asset_id].asset_name} 上的顺位未填写，已按规则默认顺位试算，须人工确认"
            )

    # ---------------- 1. 逐个标的物计算：净额 → 顺位优先受偿 → 剩余款项 ----------------
    asset_results: list[AssetAllocation] = []
    pool_entries: list[dict[str, Any]] = []  # 进入分配池的资金条目（标的物剩余 + 普通来源）
    held_remainder = ZERO
    asset_unattributed = ZERO
    priority_paid_total = ZERO
    asset_expenses_total = ZERO
    asset_gross_total = ZERO

    for a in asset_list:
        a_warnings: list[str] = []
        a_trace: list[str] = []
        gross = q2(a.actual_received_amount) if a.actual_received_amount is not None else ZERO
        if a.actual_received_amount is None:
            a_warnings.append("未填写实际到账金额，按 0 计算。")
            blocked.append(f"ASSET_AMOUNT_UNKNOWN: 标的物「{a.asset_name}」未填写实际到账金额")
        expenses = a.expense_total
        charged = expenses if expenses <= gross else gross
        net_pool = q2(gross - charged)
        if expenses > gross:
            a_warnings.append(
                f"标的物处置费用 {expenses} 元高于实际到账 {gross} 元，净处置款按 0 计算，请核实。"
            )
            blocked.append(f"ASSET_EXPENSE_OVER: 标的物「{a.asset_name}」处置费用高于实际到账金额")
        asset_gross_total = q2(asset_gross_total + gross)
        asset_expenses_total = q2(asset_expenses_total + charged)
        net_initial = net_pool
        if charged > ZERO:
            a_trace.append(f"扣除标的物层面费用 {charged} 元（{'、'.join(f'{e.name}{e.amount}' for e in a.expense_items)}）。")
        a_trace.append(f"实际到账 {gross} 元，净处置款 {net_pool} 元。")

        # 校验标的物关联案件（如有填写）：不得错误关联到其他被执行人的案件
        asset_debtor = (a.debtor or "").strip()
        case_link_mismatch = False
        for cid in a.execution_case_ids:
            if cid not in case_debtors_by_id and cid not in case_debtors_by_no:
                blocked.append(
                    f"ASSET_CASE_NOT_FOUND: 标的物「{a.asset_name}」关联的执行案件 {cid} 不在本次任务中"
                )
                continue
            linked_debtor = case_debtors_by_id.get(cid, case_debtors_by_no.get(cid, ""))
            if linked_debtor and asset_debtor and linked_debtor != asset_debtor:
                third_ok = a.ownership_type == ASSET_OWNER_THIRD_PARTY and a.verified and a.share_confirmed
                if not third_ok and not _debtors_linked_for_asset(asset_debtor, linked_debtor, a.asset_id, relation_list):
                    case_link_mismatch = True
                    blocked.append(
                        f"ASSET_CASE_DEBTOR_MISMATCH: 标的物「{a.asset_name}」（归属 {asset_debtor}）"
                        f"关联的案件 {cid} 被执行人为 {linked_debtor}，主体不一致且未经确认"
                    )

        # 特殊权属情形：权属不明、共同财产未核实份额 -> 不得自动推断权利归属，净处置款整体滞留并阻断
        ownership_held = False
        if a.ownership_type == ASSET_OWNER_UNKNOWN:
            ownership_held = True
            blocked.append(
                f"ASSET_OWNERSHIP_UNKNOWN: 标的物「{a.asset_name}」权属不明，须人工核实，净处置款 {net_pool} 元暂不分配"
            )
            a_trace.append("标的物权属不明，不得自动推断归属，净处置款整体滞留。")
        elif a.ownership_type == ASSET_OWNER_CO_OWNED and not (a.verified and a.share_confirmed):
            ownership_held = True
            blocked.append(
                f"ASSET_CO_OWNED_UNCONFIRMED: 标的物「{a.asset_name}」为共同财产/共有财产，"
                f"共有份额及分割方案尚未人工核实确认，净处置款 {net_pool} 元暂不分配"
            )
            a_trace.append("共同财产尚未人工核实共有份额，不得自动分配，净处置款整体滞留。")

        # 该标的物上的优先权：只取 asset_id 精确匹配且主体/归属校验通过的债权
        raw_candidates = [r for r in results if r.is_priority and r.priority_asset_id == a.asset_id]
        candidates: list[ClaimResult] = []
        if not ownership_held:
            for r in raw_candidates:
                claim_debtor = (r.debtor or "").strip()
                if r.priority_holder and r.priority_holder.strip() != (r.creditor or "").strip():
                    blocked.append(
                        f"PRIORITY_HOLDER_MISMATCH: {r.case_no} / {r.creditor} 填报的优先权主体「{r.priority_holder}」"
                        "与申请执行人不一致，本次不予优先受偿"
                    )
                    continue
                if not asset_debtor and a.ownership_type != ASSET_OWNER_THIRD_PARTY:
                    blocked.append(
                        f"ASSET_DEBTOR_MISSING: 标的物「{a.asset_name}」未填写归属被执行人，"
                        f"{r.case_no} / {r.creditor} 的优先权暂不予优先受偿"
                    )
                    continue
                if a.ownership_type == ASSET_OWNER_THIRD_PARTY or r.priority_third_party_security:
                    if not (a.ownership_type == ASSET_OWNER_THIRD_PARTY and a.verified and a.share_confirmed and r.priority_verified):
                        blocked.append(
                            f"THIRD_PARTY_SECURITY_UNVERIFIED: {r.case_no} / {r.creditor} 在标的物「{a.asset_name}」"
                            "上涉及第三人提供担保，须人工核实担保合同、物保人及担保范围后方可优先受偿"
                        )
                        continue
                elif claim_debtor and asset_debtor and claim_debtor != asset_debtor:
                    if not _debtors_linked_for_asset(asset_debtor, claim_debtor, a.asset_id, relation_list):
                        blocked.append(
                            f"PRIORITY_DEBTOR_MISMATCH: {r.case_no} / {r.creditor}（被执行人 {claim_debtor}）"
                            f"错误关联到被执行人 {asset_debtor} 名下的标的物「{a.asset_name}」，未予优先受偿"
                        )
                        continue
                candidates.append(r)

        rows: list[PriorityPayment] = []
        asset_prio_paid = ZERO
        if ownership_held:
            pass
        elif not request.settle_priority_first:
            if raw_candidates:
                a_warnings.append("未启用「优先债权先行受偿」，该标的物上的优先权未先行受偿，请核实法律依据。")
                blocked.append(
                    f"PRIORITY_NOT_SETTLED: 标的物「{a.asset_name}」存在优先权但未启用「优先债权先行受偿」"
                )
                a_trace.append("未启用「优先债权先行受偿」，该标的物净处置款未优先清偿优先债权。")
        else:
            for rank in sorted({_rank_of(r, rank_of) for r in candidates}):
                tier = [r for r in candidates if _rank_of(r, rank_of) == rank]
                needs: list[Decimal] = []
                caps: list[Decimal] = []
                for r in tier:
                    cap = q2(r.secured_amount) if r.secured_amount is not None else ZERO
                    if cap < ZERO:
                        cap = ZERO
                    caps.append(cap)
                    needs.append(max(min(cap, remaining[r.claim_id]), ZERO))
                total_need = sum(needs, ZERO)
                if total_need <= ZERO or net_pool <= ZERO:
                    pay = [ZERO for _ in tier]
                elif net_pool >= total_need:
                    pay = needs
                else:
                    # 同一标的物、同一顺位不足额清偿：按各权利需求比例分配（尾差遵循所选规则）
                    pay = _apply_tie_break(net_pool, needs, request.tie_break, needs)
                for r, cap, need, amount in zip(tier, caps, needs, pay):
                    amount = q2(amount)
                    if amount < ZERO:
                        amount = ZERO
                    is_res = overdue_map[r.claim_id]
                    remaining[r.claim_id] = q2(remaining[r.claim_id] - amount)
                    priority_paid[r.claim_id] = q2(priority_paid[r.claim_id] + amount)
                    if is_res:
                        reserved_by_claim[r.claim_id] = q2(reserved_by_claim[r.claim_id] + amount)
                        a_trace.append(
                            f"{r.creditor} 为已知优先权人逾期未申请，优先份额 {amount} 元标记为「预留」，不列为本次发放（内部办案参考）。"
                        )
                    asset_prio_paid = q2(asset_prio_paid + amount)
                    net_pool = q2(net_pool - amount)
                    rows.append(
                        PriorityPayment(
                            claim_id=r.claim_id,
                            creditor=r.creditor,
                            case_no=r.case_no,
                            asset_id=a.asset_id,
                            asset_name=a.asset_name,
                            priority_type=r.priority_type,
                            priority_rank=rank,
                            cap=min(cap, q2(r.total_outstanding)),
                            paid=amount,
                            reserved=is_res,
                        )
                    )
                a_trace.append(
                    f"顺位 {rank}：需求 {total_need} 元，实付 {sum(pay, ZERO)} 元，剩余 {net_pool} 元。"
                )
            if not candidates and not raw_candidates:
                a_trace.append("该标的物上没有登记优先权，净处置款全部作为剩余款项处理。")

        remainder = q2(net_pool)
        if remainder <= ZERO:
            destination = "none"
        elif ownership_held:
            destination = "held_co_owned_unconfirmed" if a.ownership_type == ASSET_OWNER_CO_OWNED else "held_unattributed"
            asset_unattributed = q2(asset_unattributed + remainder)
        elif case_link_mismatch:
            destination = "held_unattributed"
            asset_unattributed = q2(asset_unattributed + remainder)
            a_trace.append(f"因标的物关联案件与归属被执行人不一致，剩余款项 {remainder} 元暂不分配。")
        elif a.ownership_type == ASSET_OWNER_THIRD_PARTY:
            destination = "held_third_party"
            held_remainder = q2(held_remainder + remainder)
            if a.remainder_to_common is True:
                blocked.append(
                    f"THIRD_PARTY_REMAINDER_FORBIDDEN: 第三人担保标的物「{a.asset_name}」剩余款项 {remainder} 元"
                    "归物保人所有，不得并入被执行人普通分配资金池"
                )
            a_trace.append(f"第三人担保标的物剩余款项 {remainder} 元归物保人所有，不并入被执行人普通分配资金池。")
        elif not asset_debtor:
            destination = "held_unattributed"
            asset_unattributed = q2(asset_unattributed + remainder)
            blocked.append(
                f"ASSET_DEBTOR_MISSING: 标的物「{a.asset_name}」未填写归属被执行人，剩余款项 {remainder} 元暂不分配"
            )
            a_trace.append(f"标的物未填写归属被执行人，剩余款项 {remainder} 元暂不分配。")
        elif a.remainder_to_common is True:
            destination = "common_pool"
            pool_entries.append(
                {
                    "source_id": f"ASSET-{a.asset_id}",
                    "source_type": "asset_remainder",
                    "asset_id": a.asset_id,
                    "debtor": asset_debtor,
                    "amount": remainder,
                    "note": f"标的物「{a.asset_name}」剩余款项（已确认并入普通分配）",
                }
            )
            a_trace.append(f"剩余款项 {remainder} 元经确认并入普通债权分配资金池。")
        elif a.remainder_to_common is False:
            destination = "held_declined"
            held_remainder = q2(held_remainder + remainder)
            a_trace.append(f"剩余款项 {remainder} 元经确认不并入本次普通分配，暂不分配。")
        else:
            destination = "held_unconfirmed"
            held_remainder = q2(held_remainder + remainder)
            blocked.append(
                f"ASSET_REMAINDER_UNCONFIRMED: 标的物「{a.asset_name}」剩余款项 {remainder} 元"
                "是否并入普通分配尚未确认，暂不分配"
            )
            a_trace.append(f"剩余款项 {remainder} 元归属未确认，暂不分配。")

        priority_paid_total = q2(priority_paid_total + asset_prio_paid)
        asset_results.append(
            AssetAllocation(
                asset_id=a.asset_id,
                asset_name=a.asset_name,
                asset_type=a.asset_type,
                debtor=a.debtor,
                gross_received=gross,
                expense_total=charged,
                net_proceeds=net_initial,
                priority_paid_total=asset_prio_paid,
                remainder=remainder,
                remainder_to_common=a.remainder_to_common,
                remainder_destination=destination,
                priorities=rows,
                expense_items=[e.to_dict() for e in a.expense_items],
                warnings=a_warnings,
                trace=a_trace,
            )
        )
        warnings.extend(f"{a.asset_name}：{w}" for w in a_warnings)
        trace.extend(f"【标的物 {a.asset_name}】{t}" for t in a_trace)

    # ---------------- 2. 非标的物来源的款项 ----------------
    pool_items: list[PoolItem] = []
    unknown_source_amount = ZERO
    for item in pool_entries:
        pool_items.append(
            PoolItem(
                source_id=item["source_id"],
                source_type=item["source_type"],
                source_type_label="标的物剩余款项",
                asset_id=item["asset_id"],
                debtor=item["debtor"],
                amount=item["amount"],
                included=True,
                reason="已确认并入普通分配",
            )
        )
    seen_source_ids: set[str] = set()
    deduped_sources: list[FundSource] = []
    for s in source_list:
        sid = (s.source_id or "").strip()
        if sid and sid in seen_source_ids:
            warnings.append(f"资金来源编号 {sid} 重复出现，后一条已忽略，避免重复计入，请核对。")
            continue
        if sid:
            seen_source_ids.add(sid)
        deduped_sources.append(s)
    source_list = deduped_sources

    for s in source_list:
        if s.source_type == FUND_SOURCE_COMMON:
            if s.amount <= ZERO:
                continue
            pool_entries.append(
                {
                    "source_id": s.source_id,
                    "source_type": "common",
                    "asset_id": s.asset_id,
                    "debtor": s.debtor,
                    "amount": q2(s.amount),
                    "note": s.note or s.source_name,
                }
            )
            pool_items.append(
                PoolItem(
                    source_id=s.source_id,
                    source_type="common",
                    source_type_label=s.source_name or s.type_label,
                    asset_id=s.asset_id,
                    debtor=s.debtor,
                    amount=q2(s.amount),
                    included=True,
                    reason=(
                        "已核实，进入普通分配资金池"
                        if getattr(s, "verified", False)
                        else "归属已登记但尚未人工核实，仅作草稿试算，阻断正式导出"
                    ),
                )
            )
        elif s.source_type == FUND_SOURCE_UNKNOWN:
            if s.amount <= ZERO:
                continue
            unknown_source_amount = q2(unknown_source_amount + s.amount)
            pool_items.append(
                PoolItem(
                    source_id=s.source_id,
                    source_type="unknown",
                    source_type_label=s.source_name or s.type_label,
                    asset_id=s.asset_id,
                    debtor=s.debtor,
                    amount=q2(s.amount),
                    included=False,
                    reason="来源/归属尚未明确，未参与分配，须人工核实",
                )
            )
            blocked.append(
                f"FUND_SOURCE_UNKNOWN: 来源或归属尚未明确的到位款 {q2(s.amount)} 元未参与分配，须人工核实"
            )
            trace.append(f"来源不明款项 {q2(s.amount)} 元暂不分配。")
        else:
            # 显式传入的 asset 来源：金额以标的物实际到账为准，这里只做校验与提示，避免重复计入
            if not s.asset_id or s.asset_id not in asset_map:
                blocked.append(
                    f"FUND_ASSET_MISMATCH: 资金来源 {s.source_id} 指向的标的物 {s.asset_id or '（未填）'} 不在本次任务中"
                )
            else:
                linked_asset = asset_map[s.asset_id]
                if s.debtor and linked_asset.debtor and s.debtor != linked_asset.debtor:
                    blocked.append(
                        f"FUND_ASSET_MISMATCH: 资金来源 {s.source_id} 归属被执行人 {s.debtor} "
                        f"与标的物「{linked_asset.asset_name}」归属 {linked_asset.debtor} 不一致"
                    )
                if linked_asset.actual_received_amount is not None and q2(s.amount) != q2(linked_asset.actual_received_amount):
                    blocked.append(
                        f"FUND_ASSET_MISMATCH: 资金来源 {s.source_id} 金额 {q2(s.amount)} 元"
                        f"与标的物「{linked_asset.asset_name}」实际到账 {q2(linked_asset.actual_received_amount)} 元不一致"
                    )
            pool_items.append(
                PoolItem(
                    source_id=s.source_id,
                    source_type=FUND_SOURCE_ASSET,
                    source_type_label=s.source_name or s.type_label,
                    asset_id=s.asset_id,
                    debtor=s.debtor,
                    amount=q2(s.amount),
                    included=False,
                    reason="标的物处置款按标的物记录单独计算，不重复计入",
                )
            )

    # ---------------- 3. 被执行人与责任关系 → 资金组 ----------------
    all_debtors: list[str] = []

    def _add_debtor(name: Any) -> None:
        value = (name or "").strip()
        if value and value not in all_debtors:
            all_debtors.append(value)

    for r in results:
        _add_debtor(r.debtor)
    for a in asset_list:
        if a.ownership_type == ASSET_OWNER_THIRD_PARTY and a.verified and a.share_confirmed:
            # 经核实的第三人物保人仅就特定标的物承担物保责任，不混入被执行人普通资金组
            continue
        _add_debtor(a.debtor)
    for entry in pool_entries:
        _add_debtor(entry["debtor"])
    for s in source_list:
        if s.source_type == FUND_SOURCE_COMMON:
            _add_debtor(s.debtor)

    single = len(all_debtors) <= 1
    groups: dict[str, list[str]] = {}
    debtor_to_group: dict[str, str] = {}
    guarantee_limits: dict[str, Decimal] = {}   # 保证人 → 责任限额
    guarantee_targets: dict[str, str] = {}      # 保证人 → 主债务人
    liability_blocked = False

    if single:
        only = all_debtors[0] if all_debtors else ""
        groups["G1"] = [only] if only else []
        if only:
            debtor_to_group[only] = "G1"
    else:
        if not relation_list:
            liability_blocked = True
            blocked.append(
                "MIXED_DEBTORS: 参与批次包含多个被执行人（" + "、".join(all_debtors) + "），"
                "未录入经确认的责任关系，不得合并分配"
            )
        else:
            dsu = _DSU()
            for d in all_debtors:
                dsu.add(d)
            covered: set[str] = set()
            guarantees: list[LiabilityRelation] = []
            for rel in relation_list:
                if not rel.verified:
                    liability_blocked = True
                    blocked.append(
                        f"LIABILITY_UNVERIFIED: 责任关系（{rel.type_label}：{'、'.join(rel.debtors) or '未填主体'}）"
                        "尚未经人工核对，不能作为合并分配依据"
                    )
                    continue
                if rel.liability_type == LIABILITY_UNKNOWN:
                    liability_blocked = True
                    blocked.append(
                        f"LIABILITY_TYPE_UNKNOWN: 责任关系 {rel.id} 类型不明（待核实），不能合并分配"
                    )
                    continue
                if rel.liability_type in (LIABILITY_JOINT, LIABILITY_JOINT_SEVERAL):
                    members = [d for d in rel.debtors if d in all_debtors]
                    strangers = [d for d in rel.debtors if d not in all_debtors]
                    if len(members) < 2 or strangers or not rel.debtors:
                        liability_blocked = True
                        blocked.append(
                            f"LIABILITY_INCOMPLETE: 责任关系 {rel.id}（{'、'.join(rel.debtors) or '未填主体'}）"
                            "与本案被执行人对不上，不能合并分配"
                        )
                        continue
                    for m in members[1:]:
                        dsu.union(members[0], m)
                    covered.update(members)
                elif rel.liability_type == LIABILITY_SOLE:
                    strangers = [d for d in rel.debtors if d not in all_debtors]
                    if not rel.debtors or strangers:
                        liability_blocked = True
                        blocked.append(
                            f"LIABILITY_INCOMPLETE: 单独责任关系 {rel.id} 的主体与本案被执行人对不上"
                        )
                        continue
                    covered.update(rel.debtors)
                elif rel.liability_type == LIABILITY_GUARANTEE:
                    gs = [d for d in rel.debtors if d in all_debtors]
                    principal = rel.principal_debtor if rel.principal_debtor in all_debtors else ""
                    if len(gs) != 1 or not principal or principal == gs[0] or rel.limit_amount is None:
                        liability_blocked = True
                        blocked.append(
                            f"LIABILITY_GUARANTEE_INCOMPLETE: 保证关系 {rel.id} 须填写保证人、主债务人与责任限额"
                        )
                        continue
                    if gs[0] in {d for r in results for d in [(r.debtor or '').strip()] if d}:
                        liability_blocked = True
                        blocked.append(
                            f"LIABILITY_GUARANTEE_MIXED: 保证人 {gs[0]} 同时是本案被执行人，"
                            "保证责任与自身债务混同，须分开处理"
                        )
                        continue
                    guarantees.append(rel)
                    covered.update(gs)
                    covered.add(principal)
            uncovered = [d for d in all_debtors if d not in covered]
            if uncovered:
                liability_blocked = True
                blocked.append(
                    f"LIABILITY_UNCOVERED: 被执行人 {'、'.join(uncovered)} 未录入经确认的责任关系，不得与其他被执行人合并分配"
                )
            if not liability_blocked:
                comp: dict[str, list[str]] = {}
                for d in all_debtors:
                    comp.setdefault(dsu.find(d), []).append(d)
                for index, members in enumerate(comp.values(), start=1):
                    gid = f"G{index}"
                    groups[gid] = list(members)
                    for m in members:
                        debtor_to_group[m] = gid
                seen_guarantors: set[str] = set()
                for rel in guarantees:
                    g = rel.debtors[0]
                    p = rel.principal_debtor
                    if g in seen_guarantors:
                        liability_blocked = True
                        blocked.append(f"LIABILITY_GUARANTEE_MULTIPLE: 保证人 {g} 存在多项保证责任，须人工分开处理")
                        continue
                    seen_guarantors.add(g)
                    if g in debtor_to_group and len(groups[debtor_to_group[g]]) > 1:
                        liability_blocked = True
                        blocked.append(
                            f"LIABILITY_GUARANTEE_MIXED: 保证人 {g} 同时与其他被执行人存在共同/连带责任，须人工分开处理"
                        )
                        continue
                    guarantee_limits[g] = q2(rel.limit_amount or ZERO)
                    guarantee_targets[g] = p

        # 责任财产范围（asset_ids 非空时限定）
        asset_scope: dict[str, set[str]] = {}
        if not liability_blocked:
            for rel in relation_list:
                if rel.verified and rel.asset_ids:
                    for d in list(rel.debtors) + ([rel.principal_debtor] if rel.principal_debtor else []):
                        if d in all_debtors:
                            asset_scope.setdefault(d, set()).update(rel.asset_ids)

    # 标的物归属与责任财产范围的对应检查
    if not single and not liability_blocked:
        for entry in pool_entries:
            if entry["source_type"] == "asset_remainder":
                owner = entry["debtor"]
                scope = asset_scope.get(owner)
                if scope is not None and entry["asset_id"] not in scope:
                    entry["_excluded"] = "该标的物不在责任关系确认的责任财产范围内，须人工核实"
                    blocked.append(
                        f"LIABILITY_ASSET_SCOPE: 标的物 {entry['asset_id']}（{owner}）不在责任关系确认的责任财产范围内"
                    )

    # ---------------- 4. 归集资金到组（或整体滞留） ----------------
    pooled_by_group: dict[str, Decimal] = {gid: ZERO for gid in groups}
    unattributed = q2(asset_unattributed)
    entry_sums = ZERO
    group_extra_trace: dict[str, list[str]] = {gid: [] for gid in groups}

    for entry in pool_entries:
        amount = q2(entry["amount"])
        entry_sums = q2(entry_sums + amount)
        if liability_blocked:
            unattributed = q2(unattributed + amount)
            continue
        if entry.get("_excluded"):
            unattributed = q2(unattributed + amount)
            pool_items.append(
                PoolItem(
                    source_id=entry["source_id"],
                    source_type=entry["source_type"],
                    source_type_label="标的物剩余款项" if entry["source_type"] == "asset_remainder" else "普通到账款项",
                    asset_id=entry["asset_id"],
                    debtor=entry["debtor"],
                    amount=amount,
                    included=False,
                    reason=entry["_excluded"],
                )
            )
            continue
        debtor = entry["debtor"]
        if not debtor and single:
            debtor = all_debtors[0] if all_debtors else ""
        if debtor in guarantee_targets:
            target_debtor = guarantee_targets[debtor]
            target_gid = debtor_to_group.get(target_debtor)
            if target_gid is None:
                unattributed = q2(unattributed + amount)
                blocked.append(f"GUARANTEE_TARGET_MISSING: 保证人 {debtor} 对应的主债务人 {target_debtor} 不在本次任务中")
                continue
            limit = guarantee_limits.get(debtor, ZERO)
            usable = min(amount, limit)
            excess = q2(amount - usable)
            guarantee_limits[debtor] = q2(limit - usable)
            if usable > ZERO:
                pooled_by_group[target_gid] = q2(pooled_by_group[target_gid] + usable)
                group_extra_trace[target_gid].append(
                    f"保证人 {debtor} 的款项 {usable} 元在保证责任限额 {limit} 元内归入主债务人 {target_debtor} 所在组。"
                )
                trace.append(f"保证人 {debtor} 款项 {usable} 元（限额 {limit} 元）归入主债务人 {target_debtor} 所在组受偿。")
            if excess > ZERO:
                # 超出保证责任限额的部分仍属保证人财产，不参与本次分配（计入暂不分配余额，不视为归属未定）
                held_remainder = q2(held_remainder + excess)
                pool_items.append(
                    PoolItem(
                        source_id=entry["source_id"] + "-excess",
                        source_type=entry["source_type"],
                        source_type_label="超出保证责任限额",
                        asset_id=entry["asset_id"],
                        debtor=debtor,
                        amount=excess,
                        included=False,
                        reason=f"超出保证责任限额 {limit} 元的部分，本次不分配",
                    )
                )
                trace.append(f"保证人 {debtor} 款项超出责任限额 {limit} 元的部分 {excess} 元不分配。")
            continue
        gid = debtor_to_group.get(debtor)
        if gid is None:
            unattributed = q2(unattributed + amount)
            reason = (
                f"款项归属主体「{debtor or '未填写'}」不在本次确认的被执行人范围内"
                if debtor
                else "款项归属被执行人未填写，无法确定归入哪一被执行人的分配组"
            )
            blocked.append(f"FUND_DEBTOR_UNKNOWN: {reason}（{amount} 元暂不分配）")
            pool_items.append(
                PoolItem(
                    source_id=entry["source_id"] + "-unattributed",
                    source_type=entry["source_type"],
                    source_type_label="归属未定款项",
                    asset_id=entry["asset_id"],
                    debtor=debtor,
                    amount=amount,
                    included=False,
                    reason=reason,
                )
            )
            continue
        pooled_by_group[gid] = q2(pooled_by_group[gid] + amount)

    pooled_total = q2(sum(pooled_by_group.values(), ZERO))

    # ---------------- 5. 扣除执行费、诉讼费（按各组资金池比例分摊） ----------------
    fee_requested = q2(request.fee_total)
    fee_deducted = ZERO
    fee_shares: dict[str, Decimal] = {gid: ZERO for gid in groups}
    if fee_requested > ZERO:
        if pooled_total > ZERO:
            fee_deducted = min(fee_requested, pooled_total)
            active = [gid for gid in groups if pooled_by_group[gid] > ZERO]
            weights = [pooled_by_group[gid] for gid in active]
            shares = _apply_tie_break(fee_deducted, weights, request.tie_break, weights)
            for gid, share in zip(active, shares):
                fee_shares[gid] = q2(share)
        if fee_requested > pooled_total:
            warnings.append(
                f"执行费、诉讼费合计 {fee_requested} 元高于可分配资金池 {pooled_total} 元，实际仅扣除 {fee_deducted} 元，请核实。"
            )
            blocked.append("FEE_OVER_POOL: 执行费、诉讼费高于可分配资金池，费用未能全额扣除")
        trace.append(
            f"优先扣除执行费 {q2(request.execution_fee)} 元、诉讼费 {q2(request.court_costs)} 元，"
            f"实际从资金池扣除 {fee_deducted} 元。"
        )

    # ---------------- 6. 各组内普通债权分配 ----------------
    group_results: list[GroupAllocation] = []
    weights_by_claim: dict[str, Decimal] = {}
    ord_money_by_claim: dict[str, Decimal] = {r.claim_id: ZERO for r in results}
    ord_double_by_claim: dict[str, Decimal] = {r.claim_id: ZERO for r in results}
    money_debt_before_by_claim: dict[str, Decimal] = {
        r.claim_id: max(ZERO, q2(r.total_outstanding - q2(r.outstanding_double_interest)))
        for r in results
    }
    basis_total = ZERO
    ordinary_basis_total = ZERO
    ordinary_pool_total = ZERO
    ordinary_allocated_total = ZERO
    ordinary_money_debt_basis = ZERO
    ordinary_money_debt_allocated = ZERO
    ordinary_double_basis = ZERO
    ordinary_double_allocated = ZERO

    for gid, members in groups.items():
        pool = q2(pooled_by_group[gid] - fee_shares[gid])
        if single:
            group_claims = list(results)
        else:
            group_claims = [r for r in results if (r.debtor or "").strip() in members]
        capacities = [ZERO if overdue_map[r.claim_id] else remaining[r.claim_id] for r in group_claims]
        weights: list[Decimal] = []
        rem_moneys: list[Decimal] = []
        rem_doubles: list[Decimal] = []
        for r, cap in zip(group_claims, capacities):
            md_before = money_debt_before_by_claim[r.claim_id]
            dbl_before = q2(r.outstanding_double_interest)
            dbl_eff = min(dbl_before, max(ZERO, q2(r.total_outstanding - md_before)))
            prio_to_money = min(md_before, priority_paid[r.claim_id])
            prio_to_double = q2(priority_paid[r.claim_id] - prio_to_money)
            rm = min(max(ZERO, q2(md_before - prio_to_money)), cap)
            rd = min(max(ZERO, q2(dbl_eff - prio_to_double)), q2(cap - rm))
            rem_moneys.append(rm)
            rem_doubles.append(rd)
            if request.basis == BASIS_PRINCIPAL:
                weight = min(_principal_after_priority(r, priority_paid[r.claim_id]), cap)
            elif request.basis == BASIS_MONEY_DEBT:
                weight = rm
            else:
                weight = cap
            weight = weight if weight > ZERO else ZERO
            weights.append(weight)
            weights_by_claim[r.claim_id] = weight
        basis_total = q2(basis_total + sum(weights, ZERO))
        g_allocated = ZERO

        if pool > ZERO and group_claims:
            if request.mode == MODE_SEQUENTIAL:
                order = sorted(
                    range(len(group_claims)),
                    key=lambda i: (
                        group_claims[i].measure_date is None,
                        group_claims[i].measure_date or date.max,
                        group_claims[i].case_no,
                        group_claims[i].claim_id,
                    ),
                )
                for i in order:
                    if pool <= ZERO:
                        break
                    pay = capacities[i] if capacities[i] <= pool else pool
                    ordinary_paid[group_claims[i].claim_id] = q2(pay)
                    pool = q2(pool - pay)
                    g_allocated = q2(g_allocated + pay)
                trace.append(f"资金组 {gid}：普通债权按执行措施先后顺序依次受偿。")
            elif request.mode == MODE_CUSTOM:
                custom_weights: list[Decimal] = []
                for r, cap in zip(group_claims, capacities):
                    w = D(request.custom_weights.get(r.claim_id, "0"))
                    if request.custom_is_percentage:
                        custom_weights.append(q2(cap * w / Decimal("100")))
                    else:
                        custom_weights.append(q2(min(w, cap)))
                if sum(custom_weights, ZERO) <= ZERO:
                    warnings.append(f"资金组 {gid}：自定义分配权重全部为 0，普通债权未分配，请检查。")
                else:
                    total_w = sum(custom_weights, ZERO)
                    allocate = pool if pool < total_w else total_w
                    pay = _apply_tie_break(allocate, custom_weights, request.tie_break, capacities)
                    for r, amount in zip(group_claims, pay):
                        ordinary_paid[r.claim_id] = q2(amount)
                        g_allocated = q2(g_allocated + amount)
                    pool = q2(pool - g_allocated)
                    if total_w < pool + g_allocated and pool > ZERO:
                        warnings.append(f"资金组 {gid}：自定义分配金额合计小于可分配金额，存在未分配余额。")
                    trace.append(f"资金组 {gid}：普通债权按自定义比例/金额分配。")
            elif request.basis == BASIS_MONEY_DEBT:
                g_md_basis = q2(sum(rem_moneys, ZERO))
                g_dbl_basis = q2(sum(rem_doubles, ZERO))
                ordinary_money_debt_basis = q2(ordinary_money_debt_basis + g_md_basis)
                ordinary_double_basis = q2(ordinary_double_basis + g_dbl_basis)
                g_md_alloc = ZERO
                g_dbl_alloc = ZERO
                if g_md_basis > ZERO and pool > ZERO:
                    alloc1 = pool if pool < g_md_basis else g_md_basis
                    pay1 = _apply_tie_break(alloc1, rem_moneys, request.tie_break, rem_moneys)
                    for r, amount in zip(group_claims, pay1):
                        ord_money_by_claim[r.claim_id] = q2(amount)
                        pool = q2(pool - amount)
                    g_md_alloc = q2(sum(pay1, ZERO))
                    ordinary_money_debt_allocated = q2(ordinary_money_debt_allocated + g_md_alloc)
                    group_extra_trace[gid].append(
                        f"普通债权第一段（金钱债务）：基数合计 {g_md_basis} 元，分配 {g_md_alloc} 元。"
                    )
                if g_dbl_basis > ZERO and pool > ZERO:
                    alloc2 = pool if pool < g_dbl_basis else g_dbl_basis
                    pay2 = _apply_tie_break(alloc2, rem_doubles, request.tie_break, rem_doubles)
                    for r, amount in zip(group_claims, pay2):
                        ord_double_by_claim[r.claim_id] = q2(amount)
                        pool = q2(pool - amount)
                    g_dbl_alloc = q2(sum(pay2, ZERO))
                    ordinary_double_allocated = q2(ordinary_double_allocated + g_dbl_alloc)
                    group_extra_trace[gid].append(
                        f"普通债权第二段（加倍利息）：基数合计 {g_dbl_basis} 元，分配 {g_dbl_alloc} 元。"
                    )
                for r in group_claims:
                    total_ord = q2(ord_money_by_claim[r.claim_id] + ord_double_by_claim[r.claim_id])
                    ordinary_paid[r.claim_id] = total_ord
                    g_allocated = q2(g_allocated + total_ord)
                if g_md_basis <= ZERO and g_dbl_basis <= ZERO:
                    warnings.append(f"资金组 {gid}：参与分配的债权基数为 0，普通债权未分配，请检查各案金钱债务及加倍利息。")
            else:
                total_w = sum(weights, ZERO)
                if total_w <= ZERO:
                    warnings.append(f"资金组 {gid}：参与分配的债权基数为 0，普通债权未分配，请检查各案未清偿本金。")
                else:
                    allocate = pool if pool < total_w else total_w
                    pay = _apply_tie_break(allocate, weights, request.tie_break, capacities)
                    for r, amount in zip(group_claims, pay):
                        ordinary_paid[r.claim_id] = q2(amount)
                        g_allocated = q2(g_allocated + amount)
                    pool = q2(pool - g_allocated)
                    group_extra_trace[gid].append(
                        f"普通债权{BASIS_LABELS[request.basis]}比例分配，"
                        f"基数合计 {total_w} 元，分配 {g_allocated} 元。"
                    )
        g_distributable = q2(pooled_by_group[gid] - fee_shares[gid])
        g_unallocated = q2(g_distributable - g_allocated)
        if g_distributable > ZERO:
            ordinary_pool_total = q2(ordinary_pool_total + g_distributable)
        if request.basis != BASIS_MONEY_DEBT or request.mode != MODE_PROPORTIONAL:
            for r, cap in zip(group_claims, capacities):
                if cap > ZERO:
                    ordinary_basis_total = q2(ordinary_basis_total + weights_by_claim.get(r.claim_id, ZERO))
        ordinary_allocated_total = q2(ordinary_allocated_total + g_allocated)
        group_results.append(
            GroupAllocation(
                group_id=gid,
                debtors=list(members),
                pooled_in=q2(pooled_by_group[gid]),
                fee_share=fee_shares[gid],
                distributable=g_distributable,
                allocated=g_allocated,
                unallocated=g_unallocated,
                claim_ids=[r.claim_id for r in group_claims],
            )
        )
        for line in group_extra_trace[gid]:
            trace.append(f"【资金组 {gid}（{'、'.join(members) or '未填被执行人'}）】{line}")

    if request.mode == MODE_PROPORTIONAL and request.basis == BASIS_MONEY_DEBT:
        if ordinary_double_allocated > ZERO:
            ordinary_basis_total = q2(ordinary_money_debt_basis + ordinary_double_basis)
            basis_total = ordinary_basis_total
        elif ordinary_money_debt_basis > ZERO:
            ordinary_basis_total = ordinary_money_debt_basis
            basis_total = ordinary_money_debt_basis
        elif ordinary_double_basis > ZERO:
            ordinary_basis_total = ordinary_double_basis
            basis_total = ordinary_double_basis

    # ---------------- 7. 汇总分配明细行 ----------------
    lines: list[AllocationLine] = []
    for r in results:
        remaining_before = q2(r.total_outstanding)
        prio_amount = q2(priority_paid[r.claim_id])
        ord_amount = q2(ordinary_paid[r.claim_id])
        if r.is_priority and r.priority_asset_id in asset_map:
            line_rank = _rank_of(r, rank_of)
            cap = min(q2(r.secured_amount), remaining_before) if r.secured_amount is not None else ZERO
        elif r.is_priority:
            line_rank = _rank_of(r, rank_of)
            cap = min(q2(r.secured_amount), remaining_before) if r.secured_amount is not None else ZERO
        else:
            line_rank = ORDINARY_RANK
            cap = ZERO
        lines.append(
            AllocationLine(
                claim_id=r.claim_id,
                creditor=r.creditor,
                case_no=r.case_no,
                priority_type=r.priority_type if r.is_priority else "none",
                priority_rank=line_rank,
                remaining_before=remaining_before,
                priority_cap=cap,
                priority_amount=prio_amount,
                ordinary_amount=ord_amount,
                measure_date=r.measure_date,
                principal_before=q2(r.outstanding_principal),
                costs_before=q2(r.outstanding_costs),
                fee_offset=ZERO,
                basis_weight=weights_by_claim.get(r.claim_id, ZERO),
                priority_asset_id=r.priority_asset_id if r.is_priority else "",
                general_interest_before=q2(r.outstanding_general_interest),
                double_interest_before=q2(r.outstanding_double_interest),
                money_debt_before=money_debt_before_by_claim[r.claim_id],
                ordinary_money_debt_amount=ord_money_by_claim[r.claim_id],
                ordinary_double_interest_amount=ord_double_by_claim[r.claim_id],
                reserved_amount=reserved_by_claim[r.claim_id],
                payout_status="reserved" if overdue_map[r.claim_id] else "payout",
            )
        )

    allocated_total = q2(sum((l.total for l in lines), ZERO))
    reserved_total = q2(sum((l.reserved_amount for l in lines), ZERO))
    disbursed_total = q2(allocated_total - reserved_total)
    distributable = q2(priority_paid_total + pooled_total - fee_deducted)
    unallocated = q2(distributable - allocated_total)
    if unallocated < ZERO:
        warnings.append("分配金额合计超过可分配金额，请立即核查。")
    for l in lines:
        if l.total > l.remaining_before:
            warnings.append(f"{l.creditor} 分配的金额超过其剩余债权，请核查。")

    # ---------------- 8. 金额闭合校验 ----------------
    common_gross_total = q2(sum((e["amount"] for e in pool_entries if e["source_type"] == "common"), ZERO))
    gross_funds = q2(asset_gross_total + common_gross_total + unknown_source_amount)
    uses = q2(asset_expenses_total + fee_deducted + distributable + held_remainder + unknown_source_amount + unattributed)
    delta = q2(gross_funds - uses)
    if delta != ZERO:
        warnings.append(f"资金闭合校验差异 {delta} 元，请立即核查。")
    reconciliation = {
        "gross_funds": str(q2(gross_funds)),
        "common_gross": str(q2(common_gross_total)),
        "asset_gross": str(q2(asset_gross_total)),
        "asset_expenses": str(q2(asset_expenses_total)),
        "fee_requested": str(q2(fee_requested)),
        "fee_deducted": str(q2(fee_deducted)),
        "priority_paid": str(q2(priority_paid_total)),
        "ordinary_allocated": str(q2(ordinary_allocated_total)),
        "distributable": str(q2(distributable)),
        "allocated_total": str(q2(allocated_total)),
        "reserved_total": str(q2(reserved_total)),
        "disbursed_total": str(q2(disbursed_total)),
        "unallocated": str(q2(unallocated)),
        "held_remainder": str(q2(held_remainder)),
        "unknown_source_amount": str(q2(unknown_source_amount)),
        "unattributed_total": str(q2(unattributed)),
        "delta": str(q2(delta)),
    }

    if not results:
        blocked.append("NO_CLAIMS: 没有可分配的债权")
    trace.append(
        f"资金合计 {gross_funds} 元（普通到账 {common_gross_total} + 标的物到账 {asset_gross_total} + 来源不明 {unknown_source_amount}）"
        f"= 标的物费用 {asset_expenses_total} + 扣除费用 {fee_deducted} + 已分配 {allocated_total} + 未分配 {unallocated} + "
        f"暂不分配余额 {held_remainder} + 来源不明 {unknown_source_amount} + 归属未定 {unattributed}（差异 {delta}）。"
    )

    return DistributionResult(
        request=request,
        distributable=distributable,
        allocated_total=allocated_total,
        unallocated=unallocated,
        lines=lines,
        tiers=[],
        warnings=warnings,
        trace=trace,
        basis_total=basis_total,
        ordinary_pool=q2(ordinary_pool_total),
        ordinary_basis_total=q2(ordinary_basis_total),
        ordinary_allocated=q2(ordinary_allocated_total),
        ordinary_money_debt_basis=ordinary_money_debt_basis,
        ordinary_money_debt_allocated=ordinary_money_debt_allocated,
        ordinary_double_basis=ordinary_double_basis,
        ordinary_double_allocated=ordinary_double_allocated,
        reserved_total=reserved_total,
        disbursed_total=disbursed_total,
        asset_mode=True,
        asset_results=asset_results,
        pool_items=pool_items,
        groups=group_results,
        unknown_source_amount=unknown_source_amount,
        held_remainder=held_remainder,
        unattributed_total=unattributed,
        blocked_reasons=blocked,
        reconciliation=reconciliation,
    )
