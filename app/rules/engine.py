"""法律规则引擎。

设计原则（对应开发纪律第 3、4 条）：
1. 规则只输出"适用 / 不适用 / 无法判断 / 被排除"的**审查结论**，不输出法律结论；
   每条规则的 auto_conclusion 恒为 false，分配结果必须由人工确认后触发。
2. 每条规则都带法律依据（source / article / text）、适用条件、排除条件、
   人工确认项和版本号，可逐条核验。
3. 规则文件带 sha256 指纹，写进核算快照，保证"结果对应哪一版规则"可追溯。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

STATUS_APPLICABLE = "applicable"
STATUS_NOT_APPLICABLE = "not_applicable"
STATUS_UNDETERMINED = "undetermined"
STATUS_EXCLUDED = "excluded"

STATUS_LABELS = {
    STATUS_APPLICABLE: "条件满足（须人工确认）",
    STATUS_NOT_APPLICABLE: "条件不满足",
    STATUS_UNDETERMINED: "事实不足，无法判断",
    STATUS_EXCLUDED: "已排除",
}


@dataclass
class LegalBasis:
    source: str
    article: str
    text: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"source": self.source, "article": self.article, "text": self.text}


@dataclass
class Rule:
    id: str
    version: str
    title: str
    category: str
    summary: str
    legal_basis: list[LegalBasis]
    applies_when: dict[str, Any]
    excludes_when: dict[str, Any]
    manual_confirm: list[str]
    auto_conclusion: bool = False
    conclusion_template: str = ""
    notes: str = ""
    effective_date: str = ""
    authority: str = "statutory"  # statutory / internal_reference
    reference_basis: list[LegalBasis] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "title": self.title,
            "category": self.category,
            "summary": self.summary,
            "authority": self.authority,
            "legal_basis": [b.to_dict() for b in self.legal_basis],
            "reference_basis": [b.to_dict() for b in self.reference_basis],
            "applies_when": self.applies_when,
            "excludes_when": self.excludes_when,
            "manual_confirm": self.manual_confirm,
            "auto_conclusion": self.auto_conclusion,
            "conclusion_template": self.conclusion_template,
            "notes": self.notes,
            "effective_date": self.effective_date,
        }


@dataclass
class RuleEvaluation:
    rule: Rule
    status: str
    reasons: list[str] = field(default_factory=list)
    pending_confirmations: list[str] = field(default_factory=list)

    @property
    def is_ready(self) -> bool:
        return self.status == STATUS_APPLICABLE and not self.pending_confirmations

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule.id,
            "rule_version": self.rule.version,
            "title": self.rule.title,
            "authority": self.rule.authority,
            "status": self.status,
            "reasons": list(self.reasons),
            "pending_confirmations": list(self.pending_confirmations),
            "legal_basis": [b.to_dict() for b in self.rule.legal_basis],
            "reference_basis": [b.to_dict() for b in self.rule.reference_basis],
        }


def _eval_condition(cond: dict[str, Any], facts: dict[str, Any]) -> bool | None:
    """三值逻辑求值：True / False / None(事实缺失)。"""
    if not cond:
        return True
    for group in ("all", "any", "none"):
        if group in cond:
            items = cond[group] or []
            values = [_eval_condition(item, facts) for item in items]
            if group == "all":
                if any(v is False for v in values):
                    return False
                if any(v is None for v in values):
                    return None
                return True
            if group == "any":
                if any(v is True for v in values):
                    return True
                if any(v is None for v in values):
                    return None
                return False
            # none
            if any(v is True for v in values):
                return False
            if any(v is None for v in values):
                return None
            return True

    field_name = cond.get("field")
    op = cond.get("op", "eq")
    target = cond.get("value")
    if field_name not in facts:
        return None
    actual = facts[field_name]
    if actual is None and op != "exists":
        return None

    try:
        if op == "eq":
            return actual == target
        if op == "ne":
            return actual != target
        if op == "in":
            return actual in (target or [])
        if op == "not_in":
            return actual not in (target or [])
        if op == "gt":
            return actual > target
        if op == "gte":
            return actual >= target
        if op == "lt":
            return actual < target
        if op == "lte":
            return actual <= target
        if op == "exists":
            return actual is not None
        if op == "truthy":
            return bool(actual)
        if op == "falsy":
            return not bool(actual)
    except TypeError:
        return None
    raise ValueError(f"未知的规则运算符：{op}")


class RuleSet:
    """规则集：加载、求值、顺位查询。"""

    def __init__(self, data: dict[str, Any], fingerprint: str, path: str = "") -> None:
        self.data = data
        self.fingerprint = fingerprint
        self.path = path
        self.version: str = data.get("rules_version", "0.0.0")
        self.updated_at: str = data.get("updated_at", "")
        self.disclaimer: str = data.get("disclaimer", "")
        self.priority_order: list[dict[str, Any]] = data.get("priority_order", [])
        self.rules: list[Rule] = [self._parse_rule(r) for r in data.get("rules", [])]

    @staticmethod
    def _parse_rule(raw: dict[str, Any]) -> Rule:
        return Rule(
            id=raw["id"],
            version=raw.get("version", "0.0.0"),
            title=raw.get("title", raw["id"]),
            category=raw.get("category", ""),
            summary=raw.get("summary", ""),
            legal_basis=[
                LegalBasis(b.get("source", ""), b.get("article", ""), b.get("text", ""))
                for b in raw.get("legal_basis", [])
            ],
            authority=raw.get("authority", "statutory"),
            reference_basis=[
                LegalBasis(b.get("source", ""), b.get("article", ""), b.get("text", ""))
                for b in raw.get("reference_basis", [])
            ],
            applies_when=raw.get("applies_when", {}),
            excludes_when=raw.get("excludes_when", {}),
            manual_confirm=list(raw.get("manual_confirm", [])),
            auto_conclusion=bool(raw.get("auto_conclusion", False)),
            conclusion_template=raw.get("conclusion_template", ""),
            notes=raw.get("notes", ""),
            effective_date=raw.get("effective_date", ""),
        )

    @classmethod
    def load(cls, path: str | Path | None = None) -> "RuleSet":
        if path is None:
            from ..resources import rules_path

            path = rules_path()
        p = Path(path)
        raw_bytes = p.read_bytes()
        data = json.loads(raw_bytes.decode("utf-8"))
        fingerprint = hashlib.sha256(raw_bytes).hexdigest()
        return cls(data, fingerprint, str(p))

    def rule(self, rule_id: str) -> Rule | None:
        for r in self.rules:
            if r.id == rule_id:
                return r
        return None

    def evaluate(
        self,
        facts: dict[str, Any],
        confirmations: dict[str, list[str]] | None = None,
    ) -> list[RuleEvaluation]:
        confirmations = confirmations or {}
        results: list[RuleEvaluation] = []
        for rule in self.rules:
            reasons: list[str] = []
            excluded = _eval_condition(rule.excludes_when, facts) if rule.excludes_when else False
            applies = _eval_condition(rule.applies_when, facts) if rule.applies_when else True
            if excluded is True:
                status = STATUS_EXCLUDED
                reasons.append("命中排除条件")
            elif applies is True:
                status = STATUS_APPLICABLE
                reasons.append("命中适用条件")
            elif applies is False:
                status = STATUS_NOT_APPLICABLE
                reasons.append("未命中适用条件")
            else:
                status = STATUS_UNDETERMINED
                reasons.append("缺少判断所需事实")
            confirmed = set(confirmations.get(rule.id, []))
            pending = [c for c in rule.manual_confirm if c not in confirmed]
            results.append(RuleEvaluation(rule=rule, status=status, reasons=reasons, pending_confirmations=pending))
        return results

    def priority_rank(self, priority_type: str) -> int:
        for item in self.priority_order:
            if item.get("type") == priority_type:
                return int(item.get("rank", 100))
        return 100

    def priority_chain(self) -> list[dict[str, Any]]:
        return sorted(self.priority_order, key=lambda i: int(i.get("rank", 100)))

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "rules_version": self.version,
            "updated_at": self.updated_at,
            "fingerprint": self.fingerprint,
            "rules": [
                {
                    "id": r.id,
                    "version": r.version,
                    "title": r.title,
                    "authority": r.authority,
                    "legal_basis": [b.to_dict() for b in r.legal_basis],
                    "reference_basis": [b.to_dict() for b in r.reference_basis],
                    "manual_confirm": r.manual_confirm,
                }
                for r in self.rules
            ],
            "priority_order": self.priority_order,
        }


def build_facts(cases: list, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """从案件数据推导规则判断所需事实。

    注意：这里只做**事实汇总**，不含任何法律判断。
    """
    extra = extra or {}
    debtor_types: list[str] = []
    claim_count = 0
    creditor_names: set[str] = set()
    judgments: dict[str, int] = {}
    has_priority = False
    has_security = False
    has_construction = False
    has_home_buyer = False
    has_tax = False
    has_payment = False
    has_guarantee_bankruptcy_stop = False
    has_lending_interest_cap = False
    has_liquidated_damages = False
    has_reserved_priority = False

    for case in cases:
        if case.debtor_type not in debtor_types:
            debtor_types.append(case.debtor_type)
        key = case.judgment_no or f"__case__{case.id}"
        for claim in case.claims:
            claim_count += 1
            creditor_names.add(claim.creditor or claim.id)
            judgments[key] = judgments.get(key, 0) + 1
            p = claim.priority.type
            if p and p != "none":
                has_priority = True
                if getattr(claim.priority, "overdue_unclaimed", False):
                    has_reserved_priority = True
            if p in ("mortgage", "pledge", "lien"):
                has_security = True
            if p == "construction":
                has_construction = True
            if p == "home_buyer":
                has_home_buyer = True
            if p == "tax":
                has_tax = True
            if claim.payments:
                has_payment = True
            if getattr(claim, "is_guarantee_claim", False) and getattr(claim, "principal_debtor_bankruptcy_date", None):
                has_guarantee_bankruptcy_stop = True
            if (
                getattr(claim, "lending_type", "") in ("private_lending", "financial_loan")
                and getattr(claim, "interest_cap_annual_rate", None) is not None
            ):
                has_lending_interest_cap = True
            if (
                getattr(claim, "fixed_penalty", 0) > 0
                or getattr(claim, "continuous_penalty", 0) > 0
                or any(getattr(s, "is_continuous_penalty", False) for s in (claim.rate_segments or []))
            ):
                has_liquidated_damages = True

    facts: dict[str, Any] = {
        "debtor_type": debtor_types[0] if len(debtor_types) == 1 else "mixed",
        "debtor_types": debtor_types,
        "case_count": len(cases),
        "claim_count": claim_count,
        "creditor_count": len(creditor_names),
        "judgment_count": len(judgments),
        "max_creditors_per_judgment": max(judgments.values()) if judgments else 0,
        "has_priority": has_priority,
        "has_security": has_security,
        "has_construction": has_construction,
        "has_home_buyer": has_home_buyer,
        "has_tax": has_tax,
        "has_payment": has_payment,
        "has_guarantee_bankruptcy_stop": has_guarantee_bankruptcy_stop,
        "has_lending_interest_cap": has_lending_interest_cap,
        "has_liquidated_damages": has_liquidated_damages,
        "has_reserved_priority": has_reserved_priority,
        # 关键法律事实一律默认「未核实」（None），不得默认为不存在：
        # 未核实时规则引擎会给出「事实不足，无法判断」，复核阶段阻断正式文书。
        "bankruptcy_accepted": None,
        "cross_criminal": None,
        "distribution_started": True,
        "double_interest_enabled": True,
    }
    facts.update(extra)
    return facts
