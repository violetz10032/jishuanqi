"""安卓端业务控制器（纯 Python，不依赖 Kivy）。

界面层只负责渲染这里返回的结果，因此控制器可以完全在无图形环境下做自动化测试，
避免"手机界面能跑但算错"这类最难发现的问题。

手机端流程被压缩为一条「核算任务」：
新建核算 → 添加案件与债权 → 输入执行款 → 自动核算 → 人工复核 → 导出材料。
任务进度、输入草稿与关键法律事实都保存在任务记录里，断电或进程被回收后可续做。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import date, datetime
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
from ..core.models import DEBTOR_NATURAL, Case, Claim, Priority, new_entity_id
from ..core.money import D, fmt
from ..core.review import KEY_FACTS, LEVEL_BLOCKER
from ..export.snapshot import compute_payload_hash
from ..rules.engine import RuleSet
from ..service import (
    DEFAULT_CONFIRM_SCOPE,
    confirmation_scope_for_cases,
    params_from_settings,
    run_workflow,
    write_reports,
)
from .store import NS_CASE, EncryptedStore, MobileRepository
from .tasks import (
    STATUS_COMPUTED,
    STATUS_DRAFT,
    STATUS_EXPORTED,
    STATUS_REVIEWED,
    MobileTask,
    new_task_id,
)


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


# 复核提示的通俗处理建议：每个复核项都告诉使用者「哪里有问题、为什么、怎么办」
REVIEW_ACTIONS: dict[str, str] = {
    "KEY_FACT_UNKNOWN": "在「人工复核 → 法律事实」中选择「是」或「否」；未核实前只能生成草稿／待复核材料。",
    "CLAIM_TOTAL_MISMATCH": "回到「添加案件与债权」，核对本金、费用、固定利息是否重复填写或漏填。",
    "CLAIM_BALANCE_MISMATCH": "检查该债权的清偿记录与起止日期，必要时重新录入后再次核算。",
    "NEGATIVE_BALANCE": "检查清偿记录金额是否超过债权总额，或利息起止日期是否填反。",
    "NEGATIVE_AFTER": "核对本次分配到该债权的金额是否超过其剩余债权。",
    "DUPLICATE_CLAIM": "删除重复录入的债权后重新核算。",
    "DUPLICATE_PAYMENT": "确认是否为同一笔款项重复录入；是则删除一条清偿记录。",
    "PRIORITY_NOT_SETTLED": "在「执行款 → 高级设置」勾选「优先债权先行」后重新分配。",
    "PRIORITY_NO_CAP": "补充优先受偿限额（以担保合同或判决主文为准）。",
    "PRIORITY_CAP_OVER": "核对优先受偿限额是否填得过高，超出部分按普通债权处理。",
    "FEE_OVER_AMOUNT": "核对到位金额与执行费、诉讼费：费用不应超过到位款项。",
    "BASIS_ZERO": "检查分配基数；若已无剩余本金，请改用「剩余债权总额」作为基数。",
    "OVER_ALLOCATED": "重新执行分配；若仍出现，请保留快照并联系技术支持核对引擎版本。",
    "UNALLOCATED": "确认未分配余额是否为待处理款项；如需分配请检查分配方式与费用设置。",
    "CLAIM_NOT_IN_DISTRIBUTION": "确认该债权是否应参与本次分配，或先把债权金额补录正确。",
    "ALLOC_EXCEEDS_CLAIM": "核对分配基数与优先受偿限额后重新分配。",
    "RULE_UNCONFIRMED": "在「人工复核」中逐项勾选已核实的法律事实。",
    "RULE_UNDETERMINED": "补充规则判断所需事实（主体类型、优先权、清偿记录），或人工确认该规则不适用。",
    "ENGINE_WARNING": "按提示核对该债权的日期、利率与清偿记录。",
    "DISTRIBUTION_WARNING": "核对费用、基数与受偿顺序后重新分配。",
    "LPR_UNVERIFIED": "在「设置 → 计算口径」与官方公布的 LPR 核对后勾选。",
    "MIXED_DEBTORS": "确认这些案件是否属于同一被执行人；不是请分开核算。",
    "NO_CLAIMS": "先在「添加案件与债权」中录入至少一条债权。",
    "ALL_PASS": "无需处理。",
}

MONEY_REVIEW_CODES = {
    "UNALLOCATED",
    "PRIORITY_NO_CAP",
    "PRIORITY_CAP_OVER",
    "DUPLICATE_PAYMENT",
    "MIXED_DEBTORS",
}


class MobileController:
    def __init__(self, repo: MobileRepository, rules: RuleSet | None = None) -> None:
        self.repo = repo
        self.rules = rules or RuleSet.load()
        self.cases: list[Case] = []
        self.selected_case_ids: set[str] = set()
        self.cutoff: date = date.today()
        self.workflow = None
        self.task: MobileTask | None = None
        self.last_request: DistributionRequest | None = None
        self.signoff: dict[str, str] | None = None
        self._facts: dict[str, Any] = {}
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
        if self.task is not None and case_id in self.task.case_ids:
            self.task.case_ids = [cid for cid in self.task.case_ids if cid != case_id]
            self.repo.save_task(self.task, log=True)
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

    # ---------- 核算任务 ----------
    def new_task(
        self,
        *,
        name: str = "",
        debtor: str = "",
        cutoff: date | None = None,
        amount: str = "0",
        note: str = "",
    ) -> MobileTask:
        task = MobileTask(
            id=new_task_id(),
            name=name.strip(),
            debtor=debtor.strip(),
            cutoff=(cutoff or date.today()).isoformat(),
            amount=str(amount or "0"),
            note=note,
        )
        # 同一被执行人已录入的案件自动带入，避免重复录入
        if task.debtor:
            matched = [c.id for c in self.repo.list_cases() if (c.debtor or "").strip() == task.debtor]
            task.case_ids = matched
        self.repo.save_task(task, log=True)
        self.open_task(task.id)
        return self.task

    def open_task(self, task_id: str) -> MobileTask | None:
        task = self.repo.get_task(task_id)
        if task is None:
            self.last_error = "任务不存在或已被删除"
            return None
        self.task = task
        self.signoff = None
        self.workflow = None
        self.last_request = None
        self.refresh()
        self.selected_case_ids = {cid for cid in task.case_ids if any(c.id == cid for c in self.cases)}
        try:
            self.cutoff = date.fromisoformat(task.cutoff)
        except ValueError:
            self.cutoff = date.today()
        return task

    def save_task(self, *, log: bool = False, **changes: Any) -> MobileTask | None:
        """保存任务草稿：界面上的输入即时落盘，退出后可以接着编辑。"""
        if self.task is None:
            return None
        for key, value in changes.items():
            if not hasattr(self.task, key):
                raise AttributeError(f"任务没有字段：{key}")
            setattr(self.task, key, value)
        self.repo.save_task(self.task, log=log)
        return self.task

    def close_task(self) -> None:
        self.task = None
        self.workflow = None
        self.last_request = None
        self.signoff = None

    def tasks(self) -> list[MobileTask]:
        return self.repo.list_tasks()

    def open_tasks(self) -> list[MobileTask]:
        return [t for t in self.repo.list_tasks() if not t.finished]

    def recent_task(self) -> MobileTask | None:
        items = self.repo.list_tasks()
        finished = [t for t in items if t.finished]
        return (finished or items or [None])[0]

    def delete_task(self, task_id: str) -> None:
        self.repo.delete_task(task_id)
        if self.task is not None and self.task.id == task_id:
            self.close_task()

    def search_tasks(self, keyword: str) -> list[MobileTask]:
        raw = (keyword or "").strip().lower()
        items = self.repo.list_tasks()
        if not raw:
            return items
        return [
            t
            for t in items
            if raw in t.display_name.lower() or raw in (t.debtor or "").lower() or raw in (t.note or "").lower()
        ]

    def search_cases(self, keyword: str) -> list[Case]:
        raw = (keyword or "").strip().lower()
        if not raw:
            return list(self.cases)
        out = []
        for case in self.cases:
            haystack = " ".join(
                [case.case_no, case.debtor, case.court, case.judgment_no]
                + [c.creditor for c in case.claims]
            ).lower()
            if raw in haystack:
                out.append(case)
        return out

    def task_cases(self) -> list[Case]:
        if self.task is None:
            return list(self.cases)
        wanted = set(self.task.case_ids)
        return [c for c in self.cases if c.id in wanted]

    def attach_cases(self, case_ids: list[str]) -> None:
        if self.task is None:
            self.selected_case_ids = set(case_ids)
            return
        seen: list[str] = []
        for cid in list(self.task.case_ids) + list(case_ids):
            if cid not in seen:
                seen.append(cid)
        self.task.case_ids = seen
        self.repo.save_task(self.task)
        self.selected_case_ids = set(seen)

    def detach_case(self, case_id: str) -> None:
        if self.task is None:
            return
        self.task.case_ids = [cid for cid in self.task.case_ids if cid != case_id]
        self.repo.save_task(self.task)
        self.selected_case_ids.discard(case_id)

    def copy_cases_from_task(
        self,
        task_id: str,
        *,
        with_payments: bool = False,
        with_rates: bool = False,
        with_priority: bool = False,
    ) -> tuple[int, int, list[str]]:
        """从历史任务复制案件与债权到当前任务。

        默认只复制案件基本信息与债权本金/费用：历史清偿、利率分段、优先权属于
        专业判断，必须由用户明确选择是否带过来，避免把旧核算结果当新结果。
        """
        source = self.repo.get_task(task_id)
        if source is None:
            self.last_error = "要复制的历史任务不存在"
            return 0, 0, []
        if self.task is None:
            self.last_error = "请先新建核算"
            return 0, 0, []
        warnings: list[str] = []
        if with_payments:
            warnings.append("已复制历史清偿记录：请核对是否已在本案中实际发生，避免重复计算。")
        if with_rates:
            warnings.append("已复制利率分段：请核对判决主文与起算日是否仍适用。")
        if with_priority:
            warnings.append("已复制优先权信息：请核对担保物与优先受偿限额是否有变化。")
        warnings.append(f"新任务截止日为 {self.task.cutoff}，旧任务的结果与分配比例不会带入。")

        new_cases = 0
        new_claims = 0
        added_ids: list[str] = []
        now = datetime.now().isoformat(timespec="seconds")
        for case_id in source.case_ids:
            old = self.repo.get_case(case_id)
            if old is None:
                continue
            case = Case(
                id=new_entity_id("CASE"),
                case_no=old.case_no,
                debtor=old.debtor,
                debtor_type=old.debtor_type,
                court=old.court,
                judgment_no=old.judgment_no,
                effective_date=old.effective_date,
                perform_days=old.perform_days,
                expiry_date=old.expiry_date,
                measure_date=old.measure_date,
                execution_fee=old.execution_fee,
                note=f"从任务 {source.display_name} 复制于 {now}",
            )
            for claim in old.claims:
                case.claims.append(
                    Claim(
                        id=new_entity_id("CL"),
                        creditor=claim.creditor,
                        principal=claim.principal,
                        court_costs=claim.court_costs,
                        fixed_interest=claim.fixed_interest,
                        fixed_interest_date=claim.fixed_interest_date,
                        rate_segments=copy.deepcopy(claim.rate_segments) if with_rates else [],
                        interest_start=claim.interest_start if with_rates else None,
                        interest_end=claim.interest_end if with_rates else None,
                        payments=copy.deepcopy(claim.payments) if with_payments else [],
                        priority=copy.deepcopy(claim.priority) if with_priority else Priority(),
                        note=claim.note,
                    )
                )
                new_claims += 1
            self.repo.save_case(case)
            new_cases += 1
            added_ids.append(case.id)
        if added_ids:
            self.attach_cases(added_ids)
        self.refresh()
        self.repo.log("从历史任务复制案件", source.display_name, f"案件 {new_cases}，债权 {new_claims}")
        return new_cases, new_claims, warnings

    def pending_review_total(self) -> int:
        """首页「待人工复核事项」：有当前核算就实时统计，否则用任务里保存的数量。

        已完成复核（或已导出）的任务不再计入待复核数量，避免首页一直显示红点。
        """
        if self.task is not None and self.task.status in (STATUS_REVIEWED, STATUS_EXPORTED):
            return 0
        if self.workflow is not None:
            review = self.workflow.review
            return len(review.blockers) + len(review.errors) + len(review.warnings)
        return sum(t.review_open for t in self.repo.list_tasks() if t.status == STATUS_COMPUTED)

    # ---------- 自动核算 ----------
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
        elif self.task is not None and self.task.case_ids:
            selected = set(self.task.case_ids)
            cases = [c for c in all_cases if c.id in selected]
        elif self.selected_case_ids:
            cases = [c for c in all_cases if c.id in self.selected_case_ids]
        else:
            cases = all_cases
        if not cases or not any(c.claims for c in cases):
            self.last_error = "请先录入案件与债权"
            return None
        self._confirm_scope = confirmation_scope_for_cases(cases)
        if facts_extra is None:
            if self.task is not None:
                facts_extra = self.task.facts_bool()
            else:
                facts_extra = {item["field"]: None for item in KEY_FACTS}
        facts = {"lpr_verified": self.repo.get_setting("lpr_verified") == "1"}
        facts.update(facts_extra or {})
        self._facts = dict(facts)
        workflow = self._run(cases, cutoff, facts, request=None)
        if workflow is None:
            return None
        self.workflow = workflow
        self.last_request = None
        if self.task is not None:
            self.task.cutoff = cutoff.isoformat()
            self.task.status = STATUS_COMPUTED
            self.task.review_open = self.pending_review_total()
            self.repo.save_task(self.task)
        return self.workflow

    def _run(self, cases: list, cutoff: date, facts: dict, request: DistributionRequest | None):
        meta: dict[str, Any] = {
            "platform": "android",
            "operator": self.repo.get_setting("operator", ""),
        }
        if self.task is not None:
            meta["task_id"] = self.task.id
            meta["task_name"] = self.task.display_name
            meta["key_facts"] = dict(self.task.facts)
        if self.signoff:
            meta["review_signoff"] = dict(self.signoff)
        try:
            return run_workflow(
                cases=cases,
                cutoff=cutoff,
                lpr=self.repo.load_lpr(),
                rule_set=self.rules,
                confirmations=self.repo.get_confirmations(scope=self._confirm_scope),
                params=params_from_settings(self.repo.all_settings()),
                request=request,
                facts_extra=facts,
                meta=meta,
            )
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None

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
        facts = {"lpr_verified": self.repo.get_setting("lpr_verified") == "1"}
        if self.task is not None:
            facts.update(self.task.facts_bool())
        elif self._facts:
            facts.update({k: v for k, v in self._facts.items() if k != "lpr_verified"})
        else:
            facts.update({item["field"]: None for item in KEY_FACTS})
        self._facts = dict(facts)
        workflow = self._run(self.workflow.cases, self.cutoff, facts, request=request)
        if workflow is None:
            return None
        self.workflow = workflow
        self.last_request = request
        if self.task is not None:
            self.task.status = STATUS_COMPUTED
            self.task.review_open = self.pending_review_total()
            self.repo.save_task(self.task)
        return self.workflow.distribution

    # ---------- 关键法律事实 ----------
    def set_key_fact(self, field: str, value: str):
        """切换三态事实后立即重算复核结果（金额不变，只影响规则判断与阻断）。"""
        if self.task is None:
            self.last_error = "请先新建核算"
            return None
        self.task.set_fact(field, value)
        self.repo.save_task(self.task, log=True)
        if self.workflow is None:
            return None
        facts = {"lpr_verified": self.repo.get_setting("lpr_verified") == "1"}
        facts.update(self.task.facts_bool())
        workflow = self._run(self.workflow.cases, self.cutoff, facts, request=self.last_request)
        if workflow is None:
            return None
        self.workflow = workflow
        self.task.review_open = self.pending_review_total()
        self.repo.save_task(self.task)
        return self.workflow

    def facts_rows(self) -> list[dict[str, Any]]:
        rows = []
        for meta in KEY_FACTS:
            rows.append(
                {
                    **meta,
                    "value": self.task.fact_value(meta["field"]) if self.task else "unknown",
                }
            )
        return rows

    def formal_ready(self) -> bool:
        return bool(self.workflow and self.workflow.review.formal_ready)

    # ---------- 复核 ----------
    def review_rows(self) -> list[tuple[str, str, str]]:
        if not self.workflow:
            return []
        return [(i.level_label, i.title, i.detail) for i in self.workflow.review.items]

    def review_sections(self) -> list[dict[str, Any]]:
        """把复核项按「必处理 / 法律事实 / 金额核对 / 计算警告 / 已通过」分组。"""
        groups: list[dict[str, Any]] = [
            {"key": "must", "title": "必须处理", "hint": "不处理无法生成正式文书", "items": []},
            {"key": "facts", "title": "需确认的法律事实", "hint": "涉及法律判断，必须由承办人确认", "items": []},
            {"key": "money", "title": "需要核对的金额", "hint": "金额可能影响分配结果", "items": []},
            {"key": "warn", "title": "计算警告", "hint": "建议核对，不影响本次导出", "items": []},
            {"key": "passed", "title": "已通过的检查", "hint": "这些项目已自动校验通过", "items": []},
        ]
        index = {g["key"]: g for g in groups}
        if not self.workflow:
            return groups
        for item in self.workflow.review.items:
            if item.level == LEVEL_BLOCKER:
                key = "must"
            elif item.level == "error":
                key = "must"
            elif item.code.startswith("RULE_"):
                key = "facts"
            elif item.level == "warning":
                key = "money" if item.code in MONEY_REVIEW_CODES else "warn"
            else:
                key = "passed"
            index[key]["items"].append(
                {
                    "code": item.code,
                    "level": item.level,
                    "level_label": item.level_label,
                    "title": item.title,
                    "subject": item.subject,
                    "why": item.detail or "该项检查未通过自动校验。",
                    "how": item.action or REVIEW_ACTIONS.get(item.code, "请核对对应数据后重新核算。"),
                }
            )
        return groups

    def confirm_review(self, actor: str, note: str = "") -> str:
        """复核通过：记录确认人、时间、说明，并把签署信息写入不可变快照。"""
        if self.workflow is None:
            raise RuntimeError("请先执行核算与分配")
        if not self.workflow.review.passed:
            raise RuntimeError("存在计算错误，不能复核通过")
        if not self.workflow.review.formal_ready:
            raise RuntimeError("关键法律事实尚未核实，只能生成草稿／待复核材料")
        name = (actor or "").strip() or self.repo.get_setting("operator", "")
        if not name:
            raise RuntimeError("请填写复核人（可在「设置」里保存操作人）")
        self.signoff = {
            "actor": name,
            "at": datetime.now().isoformat(timespec="seconds"),
            "note": (note or "").strip(),
        }
        # 重新核算一次，让签署信息进入快照后再落库，保证快照不可变且可校验
        facts = {"lpr_verified": self.repo.get_setting("lpr_verified") == "1"}
        if self.task is not None:
            facts.update(self.task.facts_bool())
        else:
            facts.update({k: v for k, v in self._facts.items() if k != "lpr_verified"})
        workflow = self._run(
            self.workflow.cases,
            self.cutoff,
            facts,
            request=self.last_request,
        )
        if workflow is None:
            raise RuntimeError(self.last_error or "复核失败，请重试")
        self.workflow = workflow
        snapshot_id = self.repo.save_snapshot(self.workflow.snapshot)
        if self.task is not None:
            self.task.status = STATUS_REVIEWED
            self.task.snapshot_id = snapshot_id
            self.task.review_open = 0
            self.repo.save_task(self.task, log=True)
        self.repo.log("人工复核通过", name, f"快照 {snapshot_id}；说明：{self.signoff['note'] or '无'}")
        return snapshot_id

    def review_passed(self) -> bool:
        return bool(self.workflow and self.workflow.review.passed)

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

            facts_extra = {"lpr_verified": self.repo.get_setting("lpr_verified") == "1"}
            if self.task is not None:
                facts_extra.update(self.task.facts_bool())
            facts = build_facts(self.workflow.cases, facts_extra)
            self.workflow.evaluations = self.rules.evaluate(
                facts, self.repo.get_confirmations(scope=self._confirm_scope)
            )
            if self.task is not None:
                self.task.review_open = self.pending_review_total()
                self.repo.save_task(self.task)

    # ---------- 快照 ----------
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
    def export(self, out_dir: str | Path, debtor: str = "", *, draft: bool = False) -> dict[str, Path]:
        """按同一份快照导出 Word / Excel / PDF。

        - 有计算错误：一律禁止导出；
        - 关键法律事实未核实：只允许 draft=True，文件名与正文都带「草稿／待复核」标记；
        - 导出只读快照，失败不影响已有核算数据。
        """
        if self.workflow is None:
            raise RuntimeError("请先执行核算")
        review = self.workflow.review
        if not review.passed:
            raise RuntimeError("复核存在错误项，禁止导出正式文书")
        if not review.formal_ready and not draft:
            raise RuntimeError("关键法律事实尚未核实，只能生成草稿／待复核材料")
        if not debtor:
            debtors = [c.debtor.strip() for c in self.workflow.cases if (c.debtor or "").strip()]
            debtor = debtors[0] if debtors else ""
        snapshot = self.workflow.snapshot
        is_draft = bool(draft and not review.formal_ready)
        prefix = ""
        if is_draft:
            snapshot = copy.deepcopy(snapshot)
            snapshot["draft"] = True
            snapshot["meta"] = {
                **(snapshot.get("meta") or {}),
                "draft": True,
                "draft_reason": "关键法律事实未核实，仅供内部复核，不得作为正式分配方案",
            }
            snapshot["payload_hash"] = compute_payload_hash(
                {k: v for k, v in snapshot.items() if k != "payload_hash"}
            )
            prefix = "草稿-待复核-"
        paths = write_reports(snapshot, out_dir, debtor=debtor, prefix=prefix)
        self.repo.save_snapshot(snapshot)
        if self.task is not None:
            self.task.status = STATUS_DRAFT if is_draft else STATUS_EXPORTED
            self.task.snapshot_id = snapshot.get("snapshot_id", self.task.snapshot_id)
            self.repo.save_task(self.task, log=True)
        self.repo.log(
            "导出草稿材料" if is_draft else "导出正式文书",
            debtor or "被执行人",
            "、".join(p.name for p in paths.values()),
        )
        return paths

    def export_preview(self) -> dict[str, str]:
        """导出前给用户看的金额摘要，用于核对导出文件与页面一致。"""
        if self.workflow is None:
            return {}
        dist = self.workflow.distribution
        review = self.workflow.review
        return {
            "债权条数": str(len(self.workflow.results)),
            "未清偿合计": fmt(self.workflow.snapshot.get("total_outstanding", "0")),
            "可分配": fmt(dist.distributable) if dist else "—",
            "已分配": fmt(dist.allocated_total) if dist else "—",
            "复核": "通过" if review.formal_ready else ("存在错误" if not review.passed else "待核实关键事实"),
            "快照": self.workflow.snapshot.get("snapshot_id", ""),
        }

    # ---------- 批量导入（事务） ----------
    def import_rows_atomic(self, rows: list) -> tuple[int, int]:
        """批量导入：任何一行写入失败都整体回滚，绝不留下半套数据。"""
        from .importer import apply_rows

        backup = {key: value for key, value in self.repo.store.list(NS_CASE)}
        try:
            new_cases, new_claims = apply_rows(self, rows)
        except Exception:
            current = [key for key, _ in self.repo.store.list(NS_CASE)]
            for key in current:
                self.repo.store.delete(NS_CASE, key)
            for key, value in backup.items():
                self.repo.store.put(NS_CASE, key, value)
            self.refresh()
            self.repo.log("批量导入失败已回滚", "粘贴导入", "未写入任何数据")
            raise
        if self.task is not None:
            keys = {(row.case_no.strip(), row.debtor.strip()) for row in rows if row.ok}
            matched = [
                c.id for c in self.cases if ((c.case_no or "").strip(), (c.debtor or "").strip()) in keys
            ]
            self.attach_cases(matched)
        return new_cases, new_claims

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
        self.task = None
        self.last_request = None
        self.repo.log("从备份恢复存储", Path(src).name)

    # ---------- 设置 ----------
    def settings(self) -> dict[str, str]:
        return self.repo.all_settings()

    def set_setting(self, key: str, value: str) -> None:
        self.repo.set_setting(key, value)

    def audit(self, limit: int = 200) -> list[dict]:
        return self.repo.list_audit(limit)
