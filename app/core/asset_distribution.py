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
6. 任何情况下金额闭合：gross_funds = 标的物费用 + 执行费 + 可分配额 + 未分配 +
   暂不分配余额 + 来源不明款项 + 归属未定滞留款。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Callable

from .distribution import (
    BASIS_PRINCIPAL,
    MODE_CUSTOM,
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

        # 该标的物上的优先权：只取 asset_id 精确匹配的债权
        candidates = [r for r in results if r.is_priority and r.priority_asset_id == a.asset_id]
        rows: list[PriorityPayment] = []
        asset_prio_paid = ZERO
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
                remaining[r.claim_id] = q2(remaining[r.claim_id] - amount)
                priority_paid[r.claim_id] = q2(priority_paid[r.claim_id] + amount)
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
                    )
                )
            a_trace.append(
                f"顺位 {rank}：需求 {total_need} 元，实付 {sum(pay, ZERO)} 元，剩余 {net_pool} 元。"
            )
        if not candidates:
            a_trace.append("该标的物上没有登记优先权，净处置款全部作为剩余款项处理。")

        remainder = q2(net_pool)
        if remainder <= ZERO:
            destination = "none"
        elif a.remainder_to_common is True:
            destination = "common_pool"
            pool_entries.append(
                {
                    "source_id": f"ASSET-{a.asset_id}",
                    "source_type": "asset_remainder",
                    "asset_id": a.asset_id,
                    "debtor": (a.debtor or "").strip(),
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
    for s in source_list:
        if s.source_type == FUND_SOURCE_COMMON:
            if s.amount <= ZERO:
                continue
            pool_entries.append(
                {
                    "source_id": s.source_id,
                    "source_type": "common",
                    "asset_id": "",
                    "debtor": s.debtor,
                    "amount": q2(s.amount),
                    "note": s.note,
                }
            )
            pool_items.append(
                PoolItem(
                    source_id=s.source_id,
                    source_type="common",
                    source_type_label=s.type_label,
                    asset_id="",
                    debtor=s.debtor,
                    amount=q2(s.amount),
                    included=True,
                    reason="权属明确，进入普通分配资金池",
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
                    source_type_label=s.type_label,
                    asset_id="",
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
            # 显式传入的 asset 来源：金额以标的物实际到账为准，这里只做提示，避免重复计入
            pool_items.append(
                PoolItem(
                    source_id=s.source_id,
                    source_type="asset",
                    source_type_label=s.type_label,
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
        _add_debtor(a.debtor)
    for entry in pool_entries:
        _add_debtor(entry["debtor"])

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
    unattributed = ZERO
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
    if fee_requested > ZERO and pooled_total > ZERO:
        fee_deducted = min(fee_requested, pooled_total)
        active = [gid for gid in groups if pooled_by_group[gid] > ZERO]
        weights = [pooled_by_group[gid] for gid in active]
        shares = _apply_tie_break(fee_deducted, weights, request.tie_break, weights)
        for gid, share in zip(active, shares):
            fee_shares[gid] = q2(share)
        if fee_requested > pooled_total:
            warnings.append(
                f"执行费、诉讼费合计 {fee_requested} 元高于可分配资金池 {pooled_total} 元，已按资金池上限扣除，请核实。"
            )
            blocked.append("FEE_OVER_POOL: 执行费、诉讼费高于可分配资金池，费用未能全额扣除")
        trace.append(
            f"优先扣除执行费 {q2(request.execution_fee)} 元、诉讼费 {q2(request.court_costs)} 元，"
            f"实际从资金池扣除 {fee_deducted} 元。"
        )

    # ---------------- 6. 各组内普通债权分配 ----------------
    group_results: list[GroupAllocation] = []
    weights_by_claim: dict[str, Decimal] = {}
    basis_total = ZERO
    ordinary_basis_total = ZERO
    ordinary_pool_total = ZERO
    ordinary_allocated_total = ZERO

    for gid, members in groups.items():
        pool = q2(pooled_by_group[gid] - fee_shares[gid])
        if single:
            group_claims = list(results)
        else:
            group_claims = [r for r in results if (r.debtor or "").strip() in members]
        capacities = [remaining[r.claim_id] for r in group_claims]
        weights: list[Decimal] = []
        for r, cap in zip(group_claims, capacities):
            if request.basis == BASIS_PRINCIPAL:
                weight = min(_principal_after_priority(r, priority_paid[r.claim_id]), cap)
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
                        f"普通债权按{'尚未清偿本金' if request.basis == BASIS_PRINCIPAL else '剩余债权总额'}比例分配，"
                        f"基数合计 {total_w} 元，分配 {g_allocated} 元。"
                    )
        g_distributable = q2(pooled_by_group[gid] - fee_shares[gid])
        g_unallocated = q2(g_distributable - g_allocated)
        g_weights = sum(weights, ZERO)
        if g_distributable > ZERO:
            ordinary_pool_total = q2(ordinary_pool_total + g_distributable)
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
            )
        )

    allocated_total = q2(sum((l.total for l in lines), ZERO))
    distributable = q2(priority_paid_total + pooled_total - fee_deducted)
    unallocated = q2(distributable - allocated_total)
    if unallocated < ZERO:
        warnings.append("分配金额合计超过可分配金额，请立即核查。")
    for l in lines:
        if l.total > l.remaining_before:
            warnings.append(f"{l.creditor} 分配的金额超过其剩余债权，请核查。")

    # ---------------- 8. 金额闭合校验 ----------------
    gross_funds = q2(asset_gross_total + sum((e["amount"] for e in pool_entries if e["source_type"] == "common"), ZERO) + unknown_source_amount)
    uses = q2(asset_expenses_total + fee_deducted + distributable + held_remainder + unknown_source_amount + unattributed)
    delta = q2(gross_funds - uses)
    if delta != ZERO:
        warnings.append(f"资金闭合校验差异 {delta} 元，请立即核查。")
    reconciliation = {
        "gross_funds": str(gross_funds),
        "asset_gross": str(asset_gross_total),
        "asset_expenses": str(asset_expenses_total),
        "fee_deducted": str(fee_deducted),
        "priority_paid": str(priority_paid_total),
        "distributable": str(distributable),
        "allocated_total": str(allocated_total),
        "unallocated": str(unallocated),
        "held_remainder": str(held_remainder),
        "unknown_source_amount": str(unknown_source_amount),
        "unattributed_total": str(unattributed),
        "delta": str(delta),
    }

    if not results:
        blocked.append("NO_CLAIMS: 没有可分配的债权")
    trace.append(
        f"资金合计 {gross_funds} 元 = 标的物费用 {asset_expenses_total} + 扣除费用 {fee_deducted} + "
        f"可分配 {distributable} + 未分配 {unallocated} + 暂不分配余额 {held_remainder} + "
        f"来源不明 {unknown_source_amount} + 归属未定 {unattributed}（差异 {delta}）。"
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
