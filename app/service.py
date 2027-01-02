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
from .core.interest import LprTable
from .core.review import KEY_FACTS, ReviewReport, run_review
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
    "principal_and_interest": "本息并还（按未清偿比例）",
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
    meta: dict[str, Any] | None = None,
    assets: list | None = None,
    liabilities: list | None = None,
    funds: list | None = None,
    use_asset_engine: bool | None = None,
) -> WorkflowResult:
    confirmations = confirmations or {}
    params = params or EngineParams()
    facts_extra = dict(facts_extra or {})
    facts_extra.setdefault("lpr_verified", None)
    asset_list = list(assets or [])
    relation_list = list(liabilities or [])
    fund_list = list(funds or [])

    results = compute_cases(cases, cutoff, lpr, params)
    facts = build_facts(cases, facts_extra)
    evaluations = rule_set.evaluate(facts, confirmations)

    distribution: DistributionResult | None = None
    if request is not None:
        if not request.rank_map:
            request.rank_map = {item["type"]: int(item.get("rank", 100)) for item in rule_set.priority_order}
        engine_funds = fund_list if use_asset_engine is not False else []
        distribution = distribute(
            results,
            request,
            rank_of=rule_set.priority_rank,
            assets=asset_list,
            relations=relation_list,
            pool_sources=engine_funds,
        )

    debtors: list[str] = []
    for c in cases:
        name = (c.debtor or "").strip()
        if name and name not in debtors:
            debtors.append(name)
    for a in asset_list:
        if (
            getattr(a, "ownership_type", "") == "third_party"
            and getattr(a, "verified", False)
            and getattr(a, "share_confirmed", False)
        ):
            continue
        name = (getattr(a, "debtor", "") or "").strip()
        if name and name not in debtors:
            debtors.append(name)
    for f in fund_list:
        if getattr(f, "source_type", "") == "unknown":
            continue
        name = (getattr(f, "debtor", "") or "").strip()
        if name and name not in debtors:
            debtors.append(name)

    lpr_used = any(
        seg.lpr_multiple is not None or seg.lpr_plus is not None
        for c in cases
        for claim in c.claims
        for seg in claim.rate_segments
    )

    debtor_types: list[str] = []
    for c in cases:
        dt = (getattr(c, "debtor_type", "") or "").strip()
        if dt and dt not in debtor_types:
            debtor_types.append(dt)

    key_facts = {item["field"]: facts.get(item["field"]) for item in KEY_FACTS}
    review = run_review(
        results,
        distribution,
        evaluations,
        {
            "lpr_verified": facts_extra.get("lpr_verified"),
            "lpr_used": lpr_used,
            "params": params.to_dict(),
            "debtors": debtors,
            "debtor_types": debtor_types,
        },
        key_facts=key_facts,
        cases=cases,
        assets=asset_list,
        liabilities=relation_list,
        funds=fund_list,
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
        key_facts=key_facts,
        assets=asset_list,
        liabilities=relation_list,
        funds=fund_list,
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
    )


class ExportPaths(dict):
    """导出文件路径表；warnings 记录未能生成的可选材料及原因。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.warnings: list[str] = []


def _safe_file_stem(text: str, fallback: str = "执行案件") -> str:
    cleaned = "".join(ch for ch in str(text or "").strip() if ch not in '\\/:*?"<>|\r\n\t')
    cleaned = cleaned.strip(" .-_")
    return cleaned[:24] or fallback


def write_reports(
    snapshot: dict[str, Any],
    out_dir: str | Path,
    *,
    debtor: str = "",
    prefix: str = "",
    court: str = "",
) -> dict[str, Path]:
    """按同一份快照生成当事人正式文书（分配方案 Word、送达及意见确认书 Word、核算明细表 Excel、PDF）及内部存档评议笔录。"""
    from .export.docx_lite import build_docx
    from .export.word_export import DOCX_AVAILABLE, export_minutes, export_receipt, export_word

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    is_draft = bool(snapshot.get("draft"))
    cases = snapshot.get("cases") or []
    debtor_name = debtor or (cases[0].get("debtor", "") if cases else "")
    cutoff_tag = str(snapshot.get("cutoff") or "").replace("-", "")
    if prefix:
        stem = prefix.rstrip("-")
    else:
        name_part = _safe_file_stem(debtor_name, "执行案件")
        date_part = f"-{cutoff_tag}" if cutoff_tag else ""
        stem = f"{'草稿-待复核-' if is_draft else ''}{name_part}{date_part}"

    court = court or (snapshot.get("meta") or {}).get("court", "")
    word_path = out / f"{stem}-执行财产分配方案.docx"
    receipt_path = out / f"{stem}-分配方案送达及意见确认书.docx"
    minutes_path = out / f"{stem}-合议庭评议笔录（内部存档）.docx"
    excel_path = out / f"{stem}-执行款核算明细表.xlsx"
    if DOCX_AVAILABLE:
        export_word(snapshot, word_path, court=court, debtor=debtor)
        export_receipt(snapshot, receipt_path, court=court, debtor=debtor)
        export_minutes(snapshot, minutes_path, court=court, debtor=debtor)
    else:
        build_docx(snapshot, word_path, debtor=debtor, court=court, kind="plan")
        build_docx(snapshot, receipt_path, debtor=debtor, court=court, kind="receipt")
        build_docx(snapshot, minutes_path, debtor=debtor, court=court, kind="minutes")
    result = ExportPaths({
        "word": word_path,
        "receipt": receipt_path,
        "excel": export_excel(snapshot, excel_path),
        "minutes": minutes_path,
    })
    # 安卓包不内置 reportlab，改用纯 Python 的 fpdf2。PDF 是可选材料：
    # 缺库、缺中文字体或排版失败时保留已生成的 Word / Excel，并把原因告诉使用人。
    pdf_path = out / f"{stem}-执行财产分配方案.pdf"
    try:
        try:
            from .export.pdf_export import export_pdf as make_pdf
        except ImportError:
            from .export.pdf_lite import export_pdf_lite as make_pdf
        result["pdf"] = make_pdf(snapshot, pdf_path, debtor=debtor, court=court)
    except Exception as exc:
        pdf_path.unlink(missing_ok=True)
        result.warnings.append(f"PDF 未生成（{type(exc).__name__}：{exc}）")
    return result

