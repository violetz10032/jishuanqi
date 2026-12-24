"""核算结果快照。

三种导出（Word / Excel / PDF）全部只读取同一份快照，保证数据一致：
快照一旦生成即不可变，并带 SHA-256 指纹用于事后校验是否被改动。
"""

from __future__ import annotations

import hashlib
import json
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
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    return f"SNAP-{cutoff.replace('-', '')}-{stamp}"


EXPORT_DRAFT = "draft"
EXPORT_FORMAL = "formal"

EXPORT_STATE_LABELS = {
    EXPORT_DRAFT: "草稿·待人工复核",
    EXPORT_FORMAL: "正式复核版",
}

# 分配明细排版：两种排版读取同一份快照数据，金额必须完全一致
ASSET_LAYOUT_BATCH = "batch"
ASSET_LAYOUT_PER_ASSET = "per_asset"

ASSET_LAYOUT_LABELS = {
    ASSET_LAYOUT_BATCH: "按批次汇总（一张明细表）",
    ASSET_LAYOUT_PER_ASSET: "按执行标的物分表",
}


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
    facts: dict[str, Any] | None = None,
    fact_records: list | None = None,
    export_state: str = EXPORT_DRAFT,
    asset_layout: str = ASSET_LAYOUT_BATCH,
) -> dict[str, Any]:
    if export_state not in (EXPORT_DRAFT, EXPORT_FORMAL):
        raise ValueError(f"未知的导出状态：{export_state}")
    if asset_layout not in ASSET_LAYOUT_LABELS:
        raise ValueError(f"未知的分配明细排版：{asset_layout}")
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
        "export_state": export_state,
        "export_state_label": EXPORT_STATE_LABELS[export_state],
        "params": params,
        "facts": facts or {},
        "fact_records": [r.to_dict() for r in (fact_records or [])],
        "cases": [c.to_dict() for c in cases],
        "assets": [a.to_dict() for c in cases for a in getattr(c, "assets", [])],
        "asset_layout": asset_layout,
        "asset_layout_label": ASSET_LAYOUT_LABELS[asset_layout],
        "results": [r.to_dict() for r in results],
        "rule_evaluations": [e.to_dict() for e in rule_evaluations],
        "confirmations": {k: sorted(v) for k, v in confirmations.items()},
        "distribution": distribution.to_dict() if distribution is not None else None,
        "review": review.to_dict() if review is not None else None,
        "review_passed": bool(getattr(review, "passed", False)),
        "review_blocking_count": len(list(getattr(review, "blocking", []) or [])),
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
        "meta": meta,
    }
    if export_state == EXPORT_FORMAL:
        blocking = list(getattr(review, "blocking", []) or [])
        if blocking:
            titles = "；".join(f"{i.code} {i.title}" for i in blocking[:5])
            raise ValueError(
                f"存在 {len(blocking)} 项阻断问题，不得生成正式方案：{titles}"
                "（可改为导出内部草稿）"
            )

    body["payload_hash"] = compute_payload_hash(body)
    return body


def to_json(snapshot: dict[str, Any], indent: int = 2) -> str:
    return json.dumps(snapshot, ensure_ascii=False, indent=indent)


def from_json(text: str) -> dict[str, Any]:
    return json.loads(text)
