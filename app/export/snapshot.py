"""核算结果快照。

三种导出（Word / Excel / PDF）全部只读取同一份快照，保证数据一致：
快照一旦生成即不可变，并带 SHA-256 指纹用于事后校验是否被改动。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from ..version import APP_VERSION, ENGINE_VERSION

ZERO = Decimal("0")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def compute_payload_hash(body: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def _new_id(cutoff: str) -> str:
    """快照编号：截止日 + 时间戳 + 随机后缀（同一秒内多次核算/复核也不会撞号）。"""
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    return f"SNAP-{cutoff.replace('-', '')}-{stamp}-{uuid.uuid4().hex[:6]}"


def _plain(obj: Any) -> Any:
    """把模型对象转成纯 JSON 数据。"""
    if obj is None:
        return []
    return [item.to_dict() if hasattr(item, "to_dict") else dict(item) for item in obj]


def build_snapshot(
    *,
    cases: list,
    results: list,
    cutoff: str,
    params: dict[str, Any],
    rule_set,
    rule_evaluations: list,
    confirmations: dict[str, list[str]],
    distribution: Any | None,
    review: Any | None,
    meta: dict[str, Any] | None = None,
    key_facts: dict[str, Any] | None = None,
    assets: list | None = None,
    liabilities: list | None = None,
    funds: list | None = None,
) -> dict[str, Any]:
    meta = meta or {}
    totals = {
        "principal": sum((r.principal_in for r in results), ZERO),
        "court_costs": sum((r.court_costs_in for r in results), ZERO),
        "general_interest": sum((r.general_interest for r in results), ZERO),
        "double_interest": sum((r.double_interest for r in results), ZERO),
        "total_outstanding": sum((r.total_outstanding for r in results), ZERO),
    }
    body: dict[str, Any] = {
        "snapshot_id": _new_id(cutoff),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "app_version": APP_VERSION,
        "engine_version": ENGINE_VERSION,
        "cutoff": cutoff,
        "rules_version": rule_set.version,
        "rules_fingerprint": rule_set.fingerprint,
        "params": params,
        "cases": [c.to_dict() for c in cases],
        "results": [r.to_dict() for r in results],
        "rule_evaluations": [e.to_dict() for e in rule_evaluations],
        "confirmations": {k: sorted(v) for k, v in confirmations.items()},
        "distribution": distribution.to_dict() if distribution is not None else None,
        "review": review.to_dict() if review is not None else None,
        "totals": {k: str(v) for k, v in totals.items()},
        "distributable": str(distribution.distributable) if distribution is not None else "",
        "total_outstanding": str(totals["total_outstanding"]),
        "fee_summary": (
            {
                "execution_fee": str(distribution.request.execution_fee),
                "court_costs": str(distribution.request.court_costs),
                "fee_total": str(distribution.request.fee_total),
                "fee_case_no": distribution.request.fee_case_no,
            }
            if distribution is not None
            else None
        ),
        "settle_ratio": distribution.settle_ratio_percent if distribution is not None else "",
        "settle_ratio_raw": str(distribution.settle_ratio) if distribution is not None and distribution.settle_ratio is not None else "",
        "basis_total": str(distribution.basis_total) if distribution is not None else "",
        # 关键法律事实的三态取值（True / False / None=未核实），随快照留痕
        "key_facts": dict(key_facts or {}),
        # 执行标的物、多被执行人责任关系、资金来源明细（本阶段新增，旧快照无这些字段仍可校验）
        "assets": _plain(assets),
        "liabilities": _plain(liabilities),
        "funds": _plain(funds),
        "asset_mode": bool(distribution is not None and getattr(distribution, "asset_mode", False)),
        "meta": meta,
    }
    body["payload_hash"] = compute_payload_hash(body)
    return body


def to_json(snapshot: dict[str, Any], indent: int = 2) -> str:
    return json.dumps(snapshot, ensure_ascii=False, indent=indent)


def from_json(text: str) -> dict[str, Any]:
    return json.loads(text)


CENT = Decimal("0.01")


def _dec(value: Any) -> Decimal:
    if value in (None, ""):
        return ZERO
    return Decimal(str(value))


def _q(value: Decimal) -> Decimal:
    return value.quantize(CENT)


def validate_consistency(snapshot: dict[str, Any]) -> list[str]:
    """校验三份导出材料所依赖的快照内部一致性，返回问题列表（空列表=通过）。

    覆盖：快照指纹、分配合计、逐债权分配额与剩余额、分配闭合、资产模式资金闭合、
    债权余额合计。任何一项不通过都不得导出。
    """
    errors: list[str] = []
    if not isinstance(snapshot, dict) or "snapshot_id" not in snapshot:
        return ["快照格式不正确"]
    body = {k: v for k, v in snapshot.items() if k != "payload_hash"}
    if compute_payload_hash(body) != snapshot.get("payload_hash"):
        errors.append("快照指纹不一致（快照内容可能被改动）")

    results = snapshot.get("results") or []
    totals = snapshot.get("totals") or {}
    if "total_outstanding" in totals:
        expected_total = _q(sum((_dec(r.get("total_outstanding")) for r in results), ZERO))
        if _q(_dec(totals.get("total_outstanding"))) != expected_total:
            errors.append(f"债权余额合计不一致：快照合计 {totals.get('total_outstanding')}，逐债权合计 {expected_total}")

    dist = snapshot.get("distribution")
    if not dist:
        return errors

    lines = dist.get("lines") or []
    allocated = _q(_dec(dist.get("allocated_total")))
    distributable = _q(_dec(dist.get("distributable")))
    unallocated = _q(_dec(dist.get("unallocated")))
    sum_lines = _q(sum((_dec(l.get("total")) for l in lines), ZERO))
    if allocated != sum_lines:
        errors.append(f"分配合计不一致：快照 {allocated}，明细合计 {sum_lines}")
    if distributable != _q(allocated + unallocated):
        errors.append(f"分配未闭合：可分配 {distributable} ≠ 已分配 {allocated} + 未分配 {unallocated}")
    for line in lines:
        total = _q(_dec(line.get("total")))
        parts = _q(_dec(line.get("priority_amount")) + _dec(line.get("ordinary_amount")))
        if total != parts:
            errors.append(f"债权 {line.get('claim_id')} 分项之和与合计不一致")
        before = _dec(line.get("remaining_before"))
        after = _dec(line.get("remaining_after"))
        offset = _dec(line.get("fee_offset"))
        if _q(after) != _q(before - offset - total):
            errors.append(f"债权 {line.get('claim_id')} 分配后剩余额不一致")
        if after < ZERO:
            errors.append(f"债权 {line.get('claim_id')} 分配后剩余额为负")
        reserved = _q(_dec(line.get("reserved_amount")))
        if reserved < ZERO or reserved > total:
            errors.append(f"债权 {line.get('claim_id')} 预留金额超出有效范围（{reserved} / 分配额 {total}）")
        if "disbursed_amount" in line and _q(_dec(line.get("disbursed_amount"))) != _q(total - reserved):
            errors.append(
                f"债权 {line.get('claim_id')} 本次发放金额不一致：记录 {line.get('disbursed_amount')}，应为 {_q(total - reserved)}"
            )

    sum_reserved = _q(sum((_dec(l.get("reserved_amount")) for l in lines), ZERO))
    if "reserved_total" in dist and _q(_dec(dist.get("reserved_total"))) != sum_reserved:
        errors.append(f"预留合计不一致：快照 {dist.get('reserved_total')}，明细合计 {sum_reserved}")
    if "disbursed_total" in dist and _q(_dec(dist.get("disbursed_total"))) != _q(allocated - sum_reserved):
        errors.append(
            f"本次发放合计不一致：快照 {dist.get('disbursed_total')}，应为 {_q(allocated - sum_reserved)}"
        )

    sum_before = _q(sum((_dec(l.get("remaining_before")) for l in lines), ZERO))
    sum_offset = _q(sum((_dec(l.get("fee_offset")) for l in lines), ZERO))
    sum_after = _q(sum((_dec(l.get("remaining_after")) for l in lines), ZERO))
    if sum_before != _q(sum_offset + allocated + sum_after):
        errors.append(
            f"债权余额未闭合：分配前 {sum_before} ≠ 冲抵 {sum_offset} + 已分配 {allocated} + 分配后 {sum_after}"
        )

    if dist.get("asset_mode"):
        rec = dist.get("reconciliation") or {}
        delta = _q(_dec(rec.get("delta")))
        if delta != ZERO:
            errors.append(f"资金闭合差异 {delta}")
        recomposed = _q(
            _dec(rec.get("asset_expenses"))
            + _dec(rec.get("fee_deducted"))
            + _dec(rec.get("distributable"))
            + _dec(rec.get("held_remainder"))
            + _dec(rec.get("unknown_source_amount"))
            + _dec(rec.get("unattributed_total"))
        )
        gross_funds = _q(_dec(rec.get("gross_funds")))
        if recomposed != gross_funds:
            errors.append("资金去向合计与资金总额不一致")
        asset_results = dist.get("asset_results") or []
        asset_gross_sum = _q(sum((_dec(a.get("gross_received")) for a in asset_results), ZERO))
        asset_exp_sum = _q(sum((_dec(a.get("expense_total")) for a in asset_results), ZERO))
        net_sum = _q(sum((_dec(a.get("net_proceeds")) for a in asset_results), ZERO))
        if _q(asset_gross_sum - asset_exp_sum) != net_sum:
            errors.append(f"标的物净处置款不一致：到账 {asset_gross_sum} − 费用 {asset_exp_sum} ≠ 净额 {net_sum}")
        if asset_gross_sum != _q(_dec(rec.get("asset_gross"))):
            errors.append(f"标的物到账合计不一致：明细 {asset_gross_sum}，汇总 {rec.get('asset_gross')}")
        funds = snapshot.get("funds") or []
        common_sum = _q(sum((_dec(f.get("amount")) for f in funds if f.get("source_type") == "common"), ZERO))
        unknown_sum = _q(sum((_dec(f.get("amount")) for f in funds if f.get("source_type") == "unknown"), ZERO))
        if "common_gross" in rec and common_sum != _q(_dec(rec.get("common_gross"))):
            errors.append(f"普通到账款合计不一致：明细 {common_sum}，汇总 {rec.get('common_gross')}")
        if unknown_sum != _q(_dec(rec.get("unknown_source_amount"))):
            errors.append(f"来源不明款合计不一致：明细 {unknown_sum}，汇总 {rec.get('unknown_source_amount')}")
        if _q(asset_gross_sum + common_sum + unknown_sum) != gross_funds:
            errors.append(
                f"资金来源合计与资金总额不一致：标的物 {asset_gross_sum} + 普通 {common_sum} + 不明 {unknown_sum} ≠ 总额 {gross_funds}"
            )
        if _q(_dec(rec.get("allocated_total"))) != allocated:
            errors.append("汇总已分配金额与分配明细合计不一致")
        if _q(_dec(rec.get("distributable"))) != distributable:
            errors.append("汇总可分配金额与分配结果不一致")
        if _q(_dec(rec.get("unallocated"))) != unallocated:
            errors.append("汇总未分配余额与分配结果不一致")
        prio_lines = _q(sum((_dec(l.get("priority_amount")) for l in lines), ZERO))
        prio_assets = _q(sum((_dec(a.get("priority_paid_total")) for a in asset_results), ZERO))
        if prio_lines != prio_assets or prio_lines != _q(_dec(rec.get("priority_paid"))):
            errors.append(f"优先受偿合计不一致：债权行 {prio_lines}，标的物 {prio_assets}，汇总 {rec.get('priority_paid')}")
        asset_sum = _q(
            sum(
                (_dec(a.get("priority_paid_total")) + _dec(a.get("remainder")) for a in asset_results),
                ZERO,
            )
        )
        if asset_sum != net_sum:
            errors.append(f"标的物净处置款去向不一致：净额 {net_sum}，优先受偿+剩余 {asset_sum}")
    else:
        funds = snapshot.get("funds") or []
        common_funds = [f for f in funds if f.get("source_type") == "common" and _dec(f.get("amount")) > ZERO]
        if common_funds:
            common_sum = _q(sum((_dec(f.get("amount")) for f in common_funds), ZERO))
            req_amount = _q(_dec((dist.get("request") or {}).get("amount")))
            if common_sum != req_amount:
                errors.append(f"资金来源合计与到位款项不一致：来源明细 {common_sum}，到位款项 {req_amount}")
    return errors
