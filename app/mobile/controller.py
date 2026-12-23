"""安卓端业务控制器（纯 Python，不依赖 Kivy）。

界面层只负责渲染这里返回的结果，因此控制器可以完全在无图形环境下做自动化测试，
避免"手机界面能跑但算错"这类最难发现的问题。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..core.distribution import (
    BASIS_PRINCIPAL,
    MODE_PROPORTIONAL,
    TIE_LARGEST_REMAINDER,
    DistributionRequest,
    DistributionResult,
)
from ..core.models import DEBTOR_NATURAL, Case, new_entity_id
from ..core.money import D, fmt
from ..rules.engine import RuleSet
from ..service import params_from_settings, run_workflow, write_reports
from ..storage.repo import DEFAULT_CONFIRM_SCOPE, confirmation_scope_for_cases
from .store import EncryptedStore, MobileRepository


@dataclass
class ComputeSummary:
    case_no: str
    creditor: str
    principal: str
    general_interest: str
    double_interest: str
    paid: str
    outstanding: str
    priority: str


@dataclass
class DistSummary:
    case_no: str
    creditor: str
    rank: int
    priority_amount: str
    ordinary_amount: str
    total: str
    remaining_after: str


@dataclass
class Session:
    store: EncryptedStore
    repo: MobileRepository
    controller: "MobileController"


def open_session(db_path: str | Path, passphrase: str) -> Session:
    store = EncryptedStore(db_path, passphrase).open()
    repo = MobileRepository(store)
    return Session(store=store, repo=repo, controller=MobileController(repo))


class MobileController:
    def __init__(self, repo: MobileRepository, rules: RuleSet | None = None) -> None:
        self.repo = repo
        self.rules = rules or RuleSet.load()
        self.cases: list[Case] = []
        self.cutoff: date = date.today()
        self.workflow = None
        self._confirm_scope: str = DEFAULT_CONFIRM_SCOPE
        self.last_error: str = ""
        self.refresh()

    # ---------- 基础 ----------
    def refresh(self) -> None:
        self.cases = self.repo.list_cases()

    def case(self, case_id: str) -> Case | None:
        return next((c for c in self.cases if c.id == case_id), None)

    def new_case(self, case_no: str, debtor: str = "", debtor_type: str = DEBTOR_NATURAL) -> Case:
        case = Case(
            id=new_entity_id("CASE"),
            case_no=case_no or "新案件",
            debtor=debtor,
            debtor_type=debtor_type,
        )
        self.cases.append(case)
        self.repo.save_case(case)
        return case

    def save_case(self, case: Case) -> None:
        self.repo.save_case(case)
        self.refresh()

    def delete_case(self, case_id: str) -> None:
        self.repo.delete_case(case_id)
        self.refresh()

    def add_claim(self, case: Case, claim) -> None:
        case.claims.append(claim)
        self.repo.save_case(case)

    def replace_claim(self, case: Case, index: int, claim) -> None:
        case.claims[index] = claim
        self.repo.save_case(case)

    def remove_claim(self, case: Case, index: int) -> None:
        del case.claims[index]
        self.repo.save_case(case)

    # ---------- 核算 ----------
    def compute(
        self,
        cutoff: date,
        facts_extra: dict | None = None,
        case_ids: list[str] | None = None,
    ):
        self.cutoff = cutoff
        all_cases = [c for c in self.repo.list_cases()]
        self.cases = all_cases
        if case_ids is not None:
            selected = set(case_ids)
            cases = [c for c in all_cases if c.id in selected]
        else:
            cases = all_cases
        if not cases or not any(c.claims for c in cases):
            self.last_error = "请先录入案件与债权"
            return None
        self._confirm_scope = confirmation_scope_for_cases(cases)
        params = params_from_settings(self.repo.all_settings())
        facts = {
            "lpr_verified": self.repo.get_setting("lpr_verified") == "1",
        }
        facts.update(facts_extra or {})
        try:
            self.workflow = run_workflow(
                cases=cases,
                cutoff=cutoff,
                lpr=self.repo.load_lpr(),
                rule_set=self.rules,
                confirmations=self.repo.get_confirmations(scope=self._confirm_scope),
                params=params,
                request=None,
                facts_extra=facts,
                meta={"platform": "android", "operator": self.repo.get_setting("operator", "")},
            )
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None
        self.last_error = ""
        return self.workflow

    # ---------- 分配 ----------
    def distribute(
        self,
        amount: Decimal | str,
        execution_fee: Decimal | str = "0",
        mode: str = MODE_PROPORTIONAL,
        priority_first: bool = True,
        tie_break: str = TIE_LARGEST_REMAINDER,
        court_costs: Decimal | str = "0",
        basis: str = BASIS_PRINCIPAL,
        fee_case_no: str = "",
        fee_offsets_claim: bool = False,
    ):
        if self.workflow is None:
            self.last_error = "请先执行核算"
            return None
        request = DistributionRequest(
            amount=D(amount),
            execution_fee=D(execution_fee),
            court_costs=D(court_costs),
            basis=basis,
            fee_case_no=fee_case_no,
            fee_offsets_claim=fee_offsets_claim,
            mode=mode,
            settle_priority_first=priority_first,
            tie_break=tie_break,
            rank_map={item["type"]: int(item.get("rank", 100)) for item in self.rules.priority_order},
        )
        try:
            self.workflow = run_workflow(
                cases=self.workflow.cases,
                cutoff=self.cutoff,
                lpr=self.repo.load_lpr(),
                rule_set=self.rules,
                confirmations=self.repo.get_confirmations(scope=self._confirm_scope),
                params=params_from_settings(self.repo.all_settings()),
                request=request,
                facts_extra={
                    "bankruptcy_accepted": False,
                    "cross_criminal": False,
                    "lpr_verified": self.repo.get_setting("lpr_verified") == "1",
                },
                meta={"platform": "android", "operator": self.repo.get_setting("operator", "")},
            )
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None
        return self.workflow.distribution

    # ---------- 规则 ----------
    def rule_rows(self) -> list[dict[str, Any]]:
        if not self.workflow:
            return []
        rows = []
        current_conf = self.repo.get_confirmations(scope=self._confirm_scope)
        for ev in self.workflow.evaluations:
            rows.append(
                {
                    "id": ev.rule.id,
                    "title": ev.rule.title,
                    "status": ev.status_label,
                    "status_code": ev.status,
                    "pending": len(ev.pending_confirmations),
                    "confirmations": list(ev.rule.manual_confirm),
                    "confirmed": list(current_conf.get(ev.rule.id, [])),
                    "basis": "；".join(f"{b.source}{b.article}" for b in ev.rule.legal_basis),
                    "summary": ev.rule.summary,
                    "notes": ev.rule.notes,
                }
            )
        return rows

    def confirm(self, rule_id: str, item: str, confirmed: bool) -> None:
        self.repo.set_confirmation(rule_id, item, confirmed, scope=self._confirm_scope)
        if self.workflow:
            from ..rules.engine import build_facts

            facts = build_facts(
                self.workflow.cases,
                {"lpr_verified": self.repo.get_setting("lpr_verified") == "1"},
            )
            self.workflow.evaluations = self.rules.evaluate(
                facts, self.repo.get_confirmations(scope=self._confirm_scope)
            )

    # ---------- 展示数据 ----------
    def result_rows(self) -> list[ComputeSummary]:
        if not self.workflow:
            return []
        from ..core.models import PRIORITY_LABELS

        return [
            ComputeSummary(
                case_no=r.case_no,
                creditor=r.creditor,
                principal=fmt(r.principal_in),
                general_interest=fmt(r.general_interest),
                double_interest=fmt(r.double_interest),
                paid=fmt(r.total_paid),
                outstanding=fmt(r.total_outstanding),
                priority=PRIORITY_LABELS.get(r.priority_type, ""),
            )
            for r in self.workflow.results
        ]

    def distribution_rows(self) -> list[DistSummary]:
        dist = self.workflow.distribution if self.workflow else None
        if not dist:
            return []
        return [
            DistSummary(
                case_no=l.case_no,
                creditor=l.creditor,
                rank=l.priority_rank,
                priority_amount=fmt(l.priority_amount),
                ordinary_amount=fmt(l.ordinary_amount),
                total=fmt(l.total),
                remaining_after=fmt(l.remaining_after),
            )
            for l in dist.lines
        ]

    def review_rows(self) -> list[tuple[str, str, str]]:
        if not self.workflow:
            return []
        return [(i.level_label, i.title, i.detail) for i in self.workflow.review.items]

    def review_passed(self) -> bool:
        return bool(self.workflow and self.workflow.review.passed)

    # ---------- 导出 ----------
    def export(self, out_dir: str | Path, debtor: str = "") -> dict[str, Path]:
        if self.workflow is None:
            raise RuntimeError("请先执行核算")
        if not self.workflow.review.passed:
            raise RuntimeError("复核存在错误项，禁止导出正式文书")
        snapshot = self.workflow.snapshot
        paths = write_reports(snapshot, out_dir, debtor=debtor)
        self.repo.save_snapshot(snapshot)
        return paths

    # ---------- 安全 ----------
    def change_passphrase(self, old_passphrase: str, new_passphrase: str) -> None:
        self.repo.store.change_passphrase(old_passphrase, new_passphrase)
        self.repo.log("修改存储口令")

    # ---------- 设置 ----------
    def settings(self) -> dict[str, str]:
        return self.repo.all_settings()

    def set_setting(self, key: str, value: str) -> None:
        self.repo.set_setting(key, value)

    def audit(self, limit: int = 200) -> list[dict]:
        return self.repo.list_audit(limit)
