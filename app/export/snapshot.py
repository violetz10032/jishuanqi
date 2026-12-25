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
        "meta": meta,
    }
    body["payload_hash"] = compute_payload_hash(body)
    return body


def to_json(snapshot: dict[str, Any], indent: int = 2) -> str:
    return json.dumps(snapshot, ensure_ascii=False, indent=indent)


def from_json(text: str) -> dict[str, Any]:
    return json.loads(text)
