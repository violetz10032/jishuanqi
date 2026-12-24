"""业务编排层：核算 → 规则审查 → 分配 → 复核 → 快照 → 导出。

界面层与命令行都只调用这里，保证两条入口得到完全一致的结果。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from .core.distribution import DistributionRequest, DistributionResult, distribute
from .core.facts import to_fact_values
from .core.interest import LprTable
from .core.review import ReviewReport, run_review
from .core.settlement import EngineParams, compute_cases
from .export.excel_export import export_excel
from .export.snapshot import build_snapshot
from .rules.engine import RuleSet, build_facts

DEFAULT_CONFIRM_SCOPE = "__global__"


def confirmation_scope_for_cases(cases: list) -> str:
    """根据本次参与核算/分配的案件集生成稳定的规则确认作用域，避免跨案继承旧确认。"""
    ids = sorted({c.id for c in cases if getattr(c, "id", None)})
    if not ids:
        return DEFAULT_CONFIRM_SCOPE
    digest = hashlib.sha256("|".join(ids).encode("utf-8")).hexdigest()[:16]
    return f"batch:{digest}"

BUCKET_LABELS = {
    "cost": "实现债权费用",
    "general_interest": "一般债务利息",
    "principal": "本金",
    "double_interest": "加倍部分债务利息",
}


def params_from_settings(settings: dict[str, str]) -> EngineParams:
    order = [
        part.strip()
        for part in (settings.get("allocation_order") or "cost,general_interest,principal,double_interest").split(",")
        if part.strip()
    ]
    return EngineParams(
        day_basis=int(settings.get("day_basis", "365") or 365),
        double_start_rule=settings.get("double_start_rule", "next_day") or "next_day",
        double_base_includes_costs=settings.get("double_base_includes_costs", "0") == "1",
        double_base_includes_fixed_interest=settings.get("double_base_includes_fixed_interest", "0") == "1",
        allocation_order=tuple(order) if order else EngineParams().allocation_order,
    )


@dataclass
class WorkflowResult:
    cases: list
    results: list
    params: EngineParams
    rule_set: RuleSet
    evaluations: list
    confirmations: dict[str, list[str]]
    distribution: DistributionResult | None
    review: ReviewReport
    snapshot: dict[str, Any]
    facts: dict[str, Any] = field(default_factory=dict)
    fact_records: list = field(default_factory=list)


def run_workflow(
    *,
    cases: list,
    cutoff: date,
    lpr: LprTable,
    rule_set: RuleSet,
    confirmations: dict[str, list[str]] | None = None,
    params: EngineParams | None = None,
    request: DistributionRequest | None = None,
    facts_extra: dict[str, Any] | None = None,
    fact_records: list | None = None,
    export_state: str = "draft",
    asset_layout: str = "batch",
    meta: dict[str, Any] | None = None,
) -> WorkflowResult:
    confirmations = confirmations or {}
    params = params or EngineParams()
    facts_extra = dict(facts_extra or {})
    facts_extra.setdefault("lpr_verified", None)
    if fact_records:
        facts_extra.update(to_fact_values(fact_records))

    results = compute_cases(cases, cutoff, lpr, params)
    facts = build_facts(cases, facts_extra)
    evaluations = rule_set.evaluate(facts, confirmations)

    assets = [a for c in cases for a in getattr(c, "assets", [])]
    distribution: DistributionResult | None = None
    if request is not None:
        if not request.rank_map:
            request.rank_map = {item["type"]: int(item.get("rank", 100)) for item in rule_set.priority_order}
        distribution = distribute(results, request, rank_of=rule_set.priority_rank, assets=assets)

    debtors: list[str] = []
    for c in cases:
        name = (c.debtor or "").strip()
        if name and name not in debtors:
            debtors.append(name)

    review = run_review(
        results,
        distribution,
        evaluations,
        {
            "lpr_verified": facts_extra.get("lpr_verified"),
            "params": params.to_dict(),
            "debtors": debtors,
        },
        fact_records=fact_records,
        assets=assets,
    )

    snapshot = build_snapshot(
        cases=cases,
        results=results,
        cutoff=cutoff.isoformat(),
        params=params.to_dict(),
        rule_set=rule_set,
        rule_evaluations=evaluations,
        confirmations=confirmations,
        distribution=distribution,
        review=review,
        meta=meta,
        facts=facts,
        fact_records=fact_records,
        export_state=export_state,
        asset_layout=asset_layout,
    )

    return WorkflowResult(
        cases=cases,
        results=results,
        params=params,
        rule_set=rule_set,
        evaluations=evaluations,
        confirmations=confirmations,
        distribution=distribution,
        review=review,
        snapshot=snapshot,
        facts=facts,
        fact_records=list(fact_records or []),
    )


def write_reports(
    snapshot: dict[str, Any],
    out_dir: str | Path,
    *,
    debtor: str = "",
    prefix: str = "",
    court: str = "",
) -> dict[str, Path]:
    """按同一份快照生成 Word（方案+笔录）、Excel、PDF。

    导出状态（草稿／正式）由快照自身携带，三份文件一律沿用同一状态，
    不允许在此处临时提升——正式版必须是重新核算后生成的新快照。
    """
    from .export.docx_lite import build_docx
    from .export.snapshot import EXPORT_FORMAL
    from .export.word_export import DOCX_AVAILABLE, export_minutes, export_word

    blocking = int(snapshot.get("review_blocking_count") or 0)
    if snapshot.get("export_state") == EXPORT_FORMAL and blocking:
        raise ValueError(f"快照存在 {blocking} 项阻断问题，不得导出正式方案；请重新核算并解决阻断项")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    base = prefix or snapshot.get("snapshot_id", "snapshot")
    court = court or (snapshot.get("meta") or {}).get("court", "")
    word_path = out / f"{base}.docx"
    minutes_path = out / f"{base}-评议笔录.docx"
    if DOCX_AVAILABLE:
        export_word(snapshot, word_path, court=court, debtor=debtor)
        export_minutes(snapshot, minutes_path, court=court, debtor=debtor)
    else:
        build_docx(snapshot, word_path, debtor=debtor, court=court)
        build_docx(snapshot, minutes_path, debtor=debtor, court=court, kind="minutes")
    result = {
        "word": word_path,
        "minutes": minutes_path,
        "excel": export_excel(snapshot, out / f"{base}.xlsx"),
    }
    # 安卓包不内置 reportlab（其配方依赖的下载源不可用），PDF 在此环境下不产出；
    # 桌面端不受影响，仍按同一快照生成 PDF。
    try:
        from .export.pdf_export import export_pdf
    except ImportError:
        pass
    else:
        result["pdf"] = export_pdf(snapshot, out / f"{base}.pdf", debtor=debtor, court=court)
    return result
