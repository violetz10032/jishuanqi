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
from ..core.interest import LprEntry, LprTable
from ..core.models import DEBTOR_NATURAL, Case, new_entity_id
from ..core.money import D, fmt
from ..export.snapshot import compute_payload_hash
from ..rules.engine import RuleSet
from ..service import (
    DEFAULT_CONFIRM_SCOPE,
    confirmation_scope_for_cases,
    params_from_settings,
    run_workflow,
    write_reports,
)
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
        self.selected_case_ids: set[str] = set()
        self.cutoff: date = date.today()
        self.workflow = None
        self._confirm_scope: str = DEFAULT_CONFIRM_SCOPE
        self.last_error: str = ""
        self.refresh()

    # ---------- 基础 ----------
    def refresh(self) -> None:
        old_ids = {c.id for c in self.cases}
        self.cases = self.repo.list_cases()
        new_ids = {c.id for c in self.cases}
        if not old_ids:
            self.selected_case_ids = set(new_ids)
        else:
            # 保留已有勾选状态，新增加的案件默认勾选
            self.selected_case_ids = (self.selected_case_ids & new_ids) | (new_ids - old_ids)

    def set_case_selected(self, case_id: str, selected: bool) -> None:
        if selected:
            self.selected_case_ids.add(case_id)
        else:
            self.selected_case_ids.discard(case_id)

    def select_all_cases(self) -> None:
        self.selected_case_ids = {c.id for c in self.cases}

    def select_cases_by_debtor(self, debtor: str) -> int:
        target = (debtor or "").strip()
        if not target:
            return 0
        matched = {c.id for c in self.cases if (c.debtor or "").strip() == target}
        if matched:
            self.selected_case_ids = matched
        return len(matched)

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
        self.selected_case_ids.add(case.id)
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
        elif self.selected_case_ids:
            cases = [c for c in all_cases if c.id in self.selected_case_ids]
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

    def claim_detail_text(self, index: int) -> str:
        """生成单条债权的逐段计息与清偿抵充明细文本（供手机端弹窗查阅）。"""
        if not self.workflow or index < 0 or index >= len(self.workflow.results):
            return ""
        r = self.workflow.results[index]
        lines = [f"{r.case_no} / {r.creditor}", ""]
        lines.append("【逐段计息】")
        if not r.intervals:
            lines.append("（无计息分段）")
        for it in r.intervals:
            lines.append(
                f"{it.start}~{it.end}（{it.days}天） 基数 {fmt(it.principal_base)} "
                f"年利率 {float(it.annual_rate) * 100:.4f}% → 一般 {fmt(it.general_interest)}，"
                f"加倍 {fmt(it.double_interest)}"
            )
        lines.append("")
        lines.append("【清偿抵充】")
        if not r.applications:
            lines.append("（无清偿记录）")
        for a in r.applications:
            lines.append(
                f"{a.date} {fmt(a.amount)}元：费用 {fmt(a.to_cost)} / 一般息 {fmt(a.to_general_interest)} / "
                f"本金 {fmt(a.to_principal)} / 加倍息 {fmt(a.to_double_interest)} / 未分配 {fmt(a.unapplied)}"
            )
        if r.warnings:
            lines.append("")
            lines.append("【核算提示】")
            lines.extend(r.warnings)
        return "\n".join(lines)

    def review_passed(self) -> bool:
        return bool(self.workflow and self.workflow.review.passed)

    def verify_snapshot(self, snapshot_id: str) -> bool:
        snap = self.repo.get_snapshot(snapshot_id)
        if not snap:
            return False
        body = {k: v for k, v in snap.items() if k != "payload_hash"}
        return compute_payload_hash(body) == snap.get("payload_hash")

    def compare_snapshots(self, left_id: str, right_id: str) -> dict[str, Any] | None:
        """对比两份快照：总体合计、逐债权人已分/未清偿、指纹与截止日。

        手机端只读展示，不修改任何快照；返回结构供弹窗直接渲染成文本。
        """
        left = self.repo.get_snapshot(left_id)
        right = self.repo.get_snapshot(right_id)
        if not left or not right:
            self.last_error = "所选快照不存在或已被删除"
            return None

        def num(value: Any) -> Decimal:
            try:
                return Decimal(str(value if value not in (None, "") else "0"))
            except Exception:
                return Decimal("0")

        totals_labels = (
            ("principal", "本金合计"),
            ("court_costs", "费用合计"),
            ("general_interest", "一般利息"),
            ("double_interest", "加倍利息"),
            ("total_outstanding", "未清偿合计"),
        )
        left_totals = left.get("totals") or {}
        right_totals = right.get("totals") or {}
        totals = [
            {
                "label": label,
                "left": fmt(num(left_totals.get(key))),
                "right": fmt(num(right_totals.get(key))),
                "delta": fmt(num(right_totals.get(key)) - num(left_totals.get(key))),
            }
            for key, label in totals_labels
        ]

        def lines_of(snap: dict) -> dict[tuple[str, str], dict]:
            dist = snap.get("distribution") or {}
            out: dict[tuple[str, str], dict] = {}
            for line in dist.get("lines") or []:
                out[(line.get("case_no", ""), line.get("creditor", ""))] = line
            return out

        left_lines = lines_of(left)
        right_lines = lines_of(right)
        creditors = []
        for key in sorted(set(left_lines) | set(right_lines)):
            l_line = left_lines.get(key, {})
            r_line = right_lines.get(key, {})
            creditors.append(
                {
                    "case_no": key[0],
                    "creditor": key[1],
                    "left_total": fmt(num(l_line.get("total"))),
                    "right_total": fmt(num(r_line.get("total"))),
                    "delta": fmt(num(r_line.get("total")) - num(l_line.get("total"))),
                    "left_remaining": fmt(num(l_line.get("remaining_after"))),
                    "right_remaining": fmt(num(r_line.get("remaining_after"))),
                }
            )

        return {
            "left": {
                "id": left.get("snapshot_id", left_id),
                "created_at": left.get("created_at", ""),
                "cutoff": left.get("cutoff", ""),
                "settle_ratio": left.get("settle_ratio", ""),
            },
            "right": {
                "id": right.get("snapshot_id", right_id),
                "created_at": right.get("created_at", ""),
                "cutoff": right.get("cutoff", ""),
                "settle_ratio": right.get("settle_ratio", ""),
            },
            "hash_same": left.get("payload_hash") == right.get("payload_hash"),
            "totals": totals,
            "creditors": creditors,
        }

    # ---------- LPR 维护 ----------
    def lpr_entries(self) -> list[LprEntry]:
        return self.repo.load_lpr().entries

    def upsert_lpr_entry(self, effective_date: date, one_year_percent: Decimal | str, five_year_percent: Decimal | str | None = None) -> None:
        table = self.repo.load_lpr()
        one = D(one_year_percent) / Decimal("100")
        five = D(five_year_percent) / Decimal("100") if five_year_percent not in (None, "") else None
        kept = [e for e in table.entries if e.effective_date != effective_date]
        kept.append(LprEntry(effective_date=effective_date, one_year=one, five_year=five))
        self.repo.save_lpr(LprTable(kept))

    def delete_lpr_entry(self, effective_date: date) -> None:
        table = self.repo.load_lpr()
        kept = [e for e in table.entries if e.effective_date != effective_date]
        self.repo.save_lpr(LprTable(kept))

    # ---------- 导出 ----------
    def export(self, out_dir: str | Path, debtor: str = "") -> dict[str, Path]:
        if self.workflow is None:
            raise RuntimeError("请先执行核算")
        if not self.workflow.review.passed:
            raise RuntimeError("复核存在错误项，禁止导出正式文书")
        snapshot = self.workflow.snapshot
        if not debtor:
            debtors = [c.debtor.strip() for c in self.workflow.cases if (c.debtor or "").strip()]
            debtor = debtors[0] if debtors else ""
        paths = write_reports(snapshot, out_dir, debtor=debtor)
        self.repo.save_snapshot(snapshot)
        return paths

    # ---------- 安全 ----------
    def change_passphrase(self, old_passphrase: str, new_passphrase: str) -> None:
        self.repo.store.change_passphrase(old_passphrase, new_passphrase)
        self.repo.log("修改存储口令")

    def create_backup(self, dest: str | Path, backup_passphrase: str) -> Path:
        path = self.repo.store.create_backup(dest, backup_passphrase)
        self.repo.log("创建安卓加密备份", path.name)
        return path

    def restore_backup(self, src: str | Path, backup_passphrase: str) -> None:
        store = self.repo.store
        db_path = store.path
        current_pass = store.passphrase
        store.close()
        try:
            EncryptedStore.restore_backup(db_path, src, backup_passphrase)
        finally:
            store.passphrase = current_pass
            store.open()
        self.refresh()
        self.workflow = None
        self.repo.log("从备份恢复存储", Path(src).name)

    # ---------- 设置 ----------
    def settings(self) -> dict[str, str]:
        return self.repo.all_settings()

    def set_setting(self, key: str, value: str) -> None:
        self.repo.set_setting(key, value)

    def audit(self, limit: int = 200) -> list[dict]:
        return self.repo.list_audit(limit)
