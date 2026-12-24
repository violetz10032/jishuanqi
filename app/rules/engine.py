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

from ..core.facts import FACT_BY_KEY, FACT_KEYS, normalize_extra

STATUS_APPLICABLE = "applicable"
STATUS_NOT_APPLICABLE = "not_applicable"
STATUS_UNDETERMINED = "undetermined"
STATUS_EXCLUDED = "excluded"

# 规则的复核等级：决定未确认/无法判断时是阻断、须披露还是仅记录
REVIEW_BLOCK = "block"
REVIEW_WARN = "warn"
REVIEW_INFO = "info"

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
    rule_name: str = ""
    rule_version: str = ""
    legal_source: list[str] = field(default_factory=list)
    article_number: list[str] = field(default_factory=list)
    expiry_date: str = ""
    applicable_conditions: list[str] = field(default_factory=list)
    excluded_conditions: list[str] = field(default_factory=list)
    required_facts: list[str] = field(default_factory=list)
    review_level: str = REVIEW_BLOCK
    source_verified_date: str = ""

    @property
    def verified(self) -> bool:
        """条文是否已标注核验日期；未标注即视为"待法律核验"，不得伪装成已确认。"""
        return bool(self.source_verified_date)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "rule_name": self.rule_name,
            "rule_version": self.rule_version,
            "title": self.title,
            "category": self.category,
            "summary": self.summary,
            "legal_basis": [b.to_dict() for b in self.legal_basis],
            "legal_source": list(self.legal_source),
            "article_number": list(self.article_number),
            "effective_date": self.effective_date,
            "expiry_date": self.expiry_date,
            "applicable_conditions": list(self.applicable_conditions),
            "excluded_conditions": list(self.excluded_conditions),
            "required_facts": list(self.required_facts),
            "review_level": self.review_level,
            "source_verified_date": self.source_verified_date,
            "applies_when": self.applies_when,
            "excludes_when": self.excludes_when,
            "manual_confirm": self.manual_confirm,
            "auto_conclusion": self.auto_conclusion,
            "conclusion_template": self.conclusion_template,
            "notes": self.notes,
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
            "rule_name": self.rule.rule_name or self.rule.title,
            "rule_version": self.rule.rule_version or self.rule.version,
            "title": self.rule.title,
            "status": self.status,
            "reasons": list(self.reasons),
            "pending_confirmations": list(self.pending_confirmations),
            "review_level": self.rule.review_level,
            "required_facts": list(self.rule.required_facts),
            "source_verified_date": self.rule.source_verified_date,
            "legal_basis": [b.to_dict() for b in self.rule.legal_basis],
        }


def _facts_in(cond: dict[str, Any] | None) -> list[str]:
    """从条件表达式递归提取所依赖的关键事实键。"""
    if not cond:
        return []
    found: list[str] = []
    for group in ("all", "any", "none"):
        for item in cond.get(group) or []:
            found.extend(_facts_in(item))
    field_name = cond.get("field")
    if field_name in FACT_KEYS and field_name not in found:
        found.append(field_name)
    return found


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
        applies_when = raw.get("applies_when", {})
        excludes_when = raw.get("excludes_when", {})
        required = list(raw.get("required_facts") or [])
        if not required:
            # 未显式声明时，由条件表达式推导所依赖的关键事实，保证三态语义不被绕过
            for key in _facts_in(applies_when) + _facts_in(excludes_when):
                if key not in required:
                    required.append(key)
        legal_basis = [
            LegalBasis(b.get("source", ""), b.get("article", ""), b.get("text", ""))
            for b in raw.get("legal_basis", [])
        ]
        title = raw.get("title", raw["id"])
        version = raw.get("version", "0.0.0")
        return Rule(
            id=raw["id"],
            version=version,
            title=title,
            category=raw.get("category", ""),
            summary=raw.get("summary", ""),
            legal_basis=legal_basis,
            applies_when=applies_when,
            excludes_when=excludes_when,
            manual_confirm=list(raw.get("manual_confirm", [])),
            auto_conclusion=bool(raw.get("auto_conclusion", False)),
            conclusion_template=raw.get("conclusion_template", ""),
            notes=raw.get("notes", ""),
            effective_date=raw.get("effective_date", ""),
            rule_name=raw.get("rule_name") or title,
            rule_version=raw.get("rule_version") or version,
            legal_source=list(raw.get("legal_source") or [b.source for b in legal_basis]),
            article_number=list(raw.get("article_number") or [b.article for b in legal_basis]),
            expiry_date=raw.get("expiry_date") or "",
            applicable_conditions=list(raw.get("applicable_conditions") or []),
            excluded_conditions=list(raw.get("excluded_conditions") or []),
            required_facts=required,
            review_level=raw.get("review_level") or REVIEW_BLOCK,
            source_verified_date=raw.get("source_verified_date") or "",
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
            elif excluded is None:
                # 排除条件所需事实未核实：既不能说适用，也不能说已排除。
                status = STATUS_UNDETERMINED
                reasons.append("排除条件所需事实未核实，不得认定规则不适用")
            elif applies is True:
                status = STATUS_APPLICABLE
                reasons.append("命中适用条件")
            elif applies is False:
                status = STATUS_NOT_APPLICABLE
                reasons.append("未命中适用条件")
            else:
                status = STATUS_UNDETERMINED
                reasons.append("缺少判断所需事实")
            missing = [k for k in rule.required_facts if facts.get(k) is None]
            if missing and status == STATUS_APPLICABLE:
                # 必需事实未核实：即使现有条件看似命中，也不得认定规则适用
                status = STATUS_UNDETERMINED
                labels = "、".join(
                    FACT_BY_KEY[k].label if k in FACT_BY_KEY else k for k in missing
                )
                reasons.append(f"必需事实未核实：{labels}")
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
                    "rule_name": r.rule_name,
                    "rule_version": r.rule_version,
                    "title": r.title,
                    "legal_basis": [b.to_dict() for b in r.legal_basis],
                    "legal_source": list(r.legal_source),
                    "article_number": list(r.article_number),
                    "effective_date": r.effective_date,
                    "expiry_date": r.expiry_date,
                    "required_facts": list(r.required_facts),
                    "review_level": r.review_level,
                    "source_verified_date": r.source_verified_date,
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
    }
    # 关键法律事实一律从三态记录取值；未提供即为 None（未核实），
    # 不得预设为 False——那等于把"尚未调查"当成"已经确认不存在"。
    for key in FACT_KEYS:
        facts[key] = None
    facts.update(normalize_extra(extra))
    facts["double_interest_enabled"] = True
    return facts
