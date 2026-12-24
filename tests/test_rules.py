"""法律规则引擎测试。"""

from __future__ import annotations

from app.rules.engine import (
    STATUS_APPLICABLE,
    STATUS_NOT_APPLICABLE,
    RuleSet,
    build_facts,
)

from helpers import case, claim


def make_ruleset() -> RuleSet:
    return RuleSet.load()


def test_ruleset_loads_and_has_version():
    rs = make_ruleset()
    assert rs.version
    assert len(rs.rules) >= 8
    assert len(rs.fingerprint) == 64


def test_every_rule_has_legal_basis_and_no_auto_conclusion():
    rs = make_ruleset()
    for rule in rs.rules:
        assert rule.legal_basis, f"{rule.id} 缺少法律依据"
        assert rule.manual_confirm, f"{rule.id} 缺少人工确认项"
        assert rule.auto_conclusion is False, f"{rule.id} 不得自动下结论"
        assert rule.version


def test_natural_person_participation():
    cases = [
        case(
            cid="c1",
            judgment_no="（2024）民初1号",
            claims=[claim(cid="cl1", principal="100")],
        ),
        case(
            cid="c2",
            judgment_no="（2024）民初2号",
            claims=[claim(cid="cl2", principal="200")],
        ),
    ]
    facts = build_facts(cases, {"bankruptcy_accepted": "no"})
    rs = make_ruleset()
    evals = {e.rule.id: e for e in rs.evaluate(facts)}
    assert evals["R-01"].status == STATUS_APPLICABLE
    assert evals["R-02"].status == STATUS_NOT_APPLICABLE
    assert evals["R-03"].status == STATUS_APPLICABLE
    assert evals["R-01"].pending_confirmations


def test_unverified_facts_never_trigger_rules():
    """关键事实未核实时，不得判为适用，也不得判为已排除。"""
    cases = [case(claims=[claim(cid="cl1", principal="100")])]
    facts = build_facts(cases)
    assert facts["bankruptcy_accepted"] is None
    rs = make_ruleset()
    evals = {e.rule.id: e for e in rs.evaluate(facts)}
    assert evals["R-01"].status == "undetermined"
    assert "未核实" in " ".join(evals["R-01"].reasons)
    assert not evals["R-01"].is_ready


def test_legal_person_sequence():
    cases = [
        case(
            cid="c1",
            debtor_type="legal_person",
            claims=[claim(cid="cl1", principal="100")],
        )
    ]
    facts = build_facts(cases, {"bankruptcy_accepted": "no"})
    rs = make_ruleset()
    evals = {e.rule.id: e for e in rs.evaluate(facts)}
    assert evals["R-02"].status == STATUS_APPLICABLE
    assert evals["R-10"].status == STATUS_APPLICABLE
    assert evals["R-01"].status == STATUS_NOT_APPLICABLE


def test_priority_rule_triggered():
    from app.core.models import Priority

    cases = [
        case(claims=[claim(cid="cl1", principal="100", priority=Priority(type="mortgage", secured_amount=100))])
    ]
    facts = build_facts(cases)
    assert facts["has_priority"] is True
    assert facts["has_security"] is True
    rs = make_ruleset()
    evals = {e.rule.id: e for e in rs.evaluate(facts)}
    assert evals["R-05"].status == STATUS_APPLICABLE


def test_bankruptcy_acceptance_excludes_participation():
    cases = [case(claims=[claim(cid="cl1", principal="100")])]
    facts = build_facts(cases, {"bankruptcy_accepted": True})
    rs = make_ruleset()
    evals = {e.rule.id: e for e in rs.evaluate(facts)}
    assert evals["R-01"].status == "excluded"
    assert evals["R-02"].status == "excluded" or evals["R-02"].status == STATUS_NOT_APPLICABLE


def test_confirmations_clear_pending():
    cases = [case(claims=[claim(cid="cl1", principal="100")])]
    facts = build_facts(cases, {"bankruptcy_accepted": "no"})
    rs = make_ruleset()
    rule = rs.rule("R-01")
    evals = rs.evaluate(facts, {"R-01": list(rule.manual_confirm)})
    target = [e for e in evals if e.rule.id == "R-01"][0]
    assert target.pending_confirmations == []
    assert target.is_ready


def test_priority_rank_lookup():
    rs = make_ruleset()
    assert rs.priority_rank("home_buyer") < rs.priority_rank("construction")
    assert rs.priority_rank("construction") < rs.priority_rank("mortgage")
    assert rs.priority_rank("none") == 100


def test_fingerprint_is_stable():
    a = make_ruleset()
    b = make_ruleset()
    assert a.fingerprint == b.fingerprint


REQUIRED_RULE_FIELDS = [
    "id",
    "rule_name",
    "rule_version",
    "legal_source",
    "article_number",
    "effective_date",
    "expiry_date",
    "applicable_conditions",
    "excluded_conditions",
    "required_facts",
    "review_level",
    "source_verified_date",
    "legal_basis",
    "manual_confirm",
]


def test_rule_library_declares_audit_fields():
    """每条规则都必须带任务书要求的核验字段，未核验的要留空而不是伪装已确认。"""
    rs = make_ruleset()
    for raw in rs.data["rules"]:
        for key in REQUIRED_RULE_FIELDS:
            assert key in raw, f"{raw['id']} 缺少字段 {key}"
        assert raw["rule_name"]
        assert raw["rule_version"] == raw["version"]
        assert raw["legal_source"], f"{raw['id']} 缺少法律来源"
        assert raw["article_number"], f"{raw['id']} 缺少条款编号"
        assert raw["applicable_conditions"], f"{raw['id']} 缺少适用条件说明"
        assert raw["review_level"] in ("block", "warn", "info")
        # 未完成正式核验的必须留空，不得编造核验日期
        assert raw["source_verified_date"] in (None, "")


def test_r02_requires_bankruptcy_state_fact():
    """企业法人执行顺序不得仅凭主体身份成立：破产状态未核实即无法判断。"""
    cases = [case(cid="c1", debtor_type="legal_person", claims=[claim(cid="cl1", principal="100")])]
    rs = make_ruleset()

    unknown = {e.rule.id: e for e in rs.evaluate(build_facts(cases))}
    assert unknown["R-02"].status == "undetermined"
    assert "bankruptcy_accepted" in unknown["R-02"].rule.required_facts

    confirmed = {e.rule.id: e for e in rs.evaluate(build_facts(cases, {"bankruptcy_accepted": "no"}))}
    assert confirmed["R-02"].status == STATUS_APPLICABLE


def test_rule_snapshot_records_review_level_and_verification():
    snap = make_ruleset().to_snapshot()
    for item in snap["rules"]:
        assert "required_facts" in item
        assert item["review_level"] in ("block", "warn", "info")
        assert "source_verified_date" in item
