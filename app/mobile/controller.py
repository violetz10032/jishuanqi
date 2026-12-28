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
    BASIS_MONEY_DEBT,
    MODE_PROPORTIONAL,
    MODE_SEQUENTIAL,
    TIE_LARGEST_REMAINDER,
    DistributionRequest,
    DistributionResult,
)
from ..core.interest import LprEntry, LprTable
from ..core.models import (
    ASSET_OTHER,
    ASSET_OWNER_CO_OWNED,
    ASSET_OWNER_DEBTOR,
    ASSET_OWNER_LABELS,
    ASSET_OWNER_THIRD_PARTY,
    ASSET_OWNER_UNKNOWN,
    ASSET_STATUS_FAILED,
    ASSET_STATUS_LABELS,
    ASSET_STATUS_RECEIVED,
    ASSET_STATUS_UNKNOWN,
    ASSET_TYPE_LABELS,
    DEBTOR_LEGAL_PERSON,
    DEBTOR_NATURAL,
    DEBTOR_OTHER_ORG,
    DEBTOR_TYPE_LABELS,
    FUND_SOURCE_ASSET,
    FUND_SOURCE_COMMON,
    FUND_SOURCE_LABELS,
    FUND_SOURCE_UNKNOWN,
    LIABILITY_GUARANTEE,
    LIABILITY_LABELS,
    LIABILITY_UNKNOWN,
    LIABILITY_JOINT,
    LIABILITY_JOINT_SEVERAL,
    LIABILITY_SOLE,
    PRIORITY_LABELS,
    AssetExpense,
    Case,
    Claim,
    EnforcementAsset,
    FundSource,
    LiabilityRelation,
    Priority,
    new_entity_id,
)
from ..core.money import D, ZERO, fmt, q2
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
from .store import NS_ASSET, NS_CASE, VaultError, EncryptedStore, MobileRepository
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
    "PRIORITY_NOT_SETTLED": "在「执行款 → 高级设置」启用「优先债权先行受偿」后重新分配。",
    "PRIORITY_NO_CAP": "编辑该债权，补充优先受偿限额（以担保合同、登记簿或判决主文为准）并重新核对。",
    "PRIORITY_CAP_OVER": "核对优先受偿限额是否填得过高，超出部分按普通债权处理。",
    "PRIORITY_ASSET_MISSING": "编辑该债权，在「优先权」中选择对应的执行标的物；未关联标的物的优先权不能优先受偿。",
    "PRIORITY_ASSET_NOT_FOUND": "该优先权指向的标的物不在本任务中：请在「执行标的物」中补录，或改选正确的标的物。",
    "PRIORITY_RANK_MISSING": "在同一标的物的多个优先权中填写明确顺位（第 1、2…顺位），并核对登记时间。",
    "PRIORITY_UNVERIFIED": "核对优先权类型、标的物、顺位、登记、限额与权利范围后，点「确认优先权已核对」。",
    "PRIORITY_REGISTRATION_UNKNOWN": "补充该抵押权/质权是否办理登记；未登记会影响顺位与对抗效力。",
    "PRIORITY_REGISTRATION_DATE_MISSING": "建议补充登记日期，便于核对顺位。",
    "PRIORITY_UNREGISTERED": "核实未登记的原因及其对抗效力。",
    "PRIORITY_SCOPE_MISSING": "编辑该债权并补充优先权权利范围（担保范围/工程款范围）后重新核对。",
    "PRIORITY_OVERDUE_RESERVED": "核对已知优先权人通知送达记录与逾期未申请事实，确认预留份额管理/提存方式（内部办案参考，不得写入方案法律依据）。",
    "PRIORITY_DEBTOR_MISMATCH": "核对优先权所属案件被执行人与标的物归属被执行人；若确属第三人担保或共同/连带责任，请先人工核实登记。",
    "PRIORITY_HOLDER_MISMATCH": "核对优先权主体与申请执行人是否一致，存在债权转让或代位情形须补充书面依据。",
    "THIRD_PARTY_SECURITY_UNVERIFIED": "第三人提供担保不得自动推断：请核对担保合同、物保人及担保范围后，在标的物和优先权中确认已核实。",
    "THIRD_PARTY_REMAINDER_FORBIDDEN": "第三人担保标的物清偿担保债权后的剩余款项归物保人所有，请改为「不并入普通分配」。",
    "ASSET_UNVERIFIED": "在「执行标的物」中核对权属、成交金额、实际到账金额与费用后，点「确认标的物已核对」。",
    "ASSET_AMOUNT_UNKNOWN": "填写该标的物的实际到账金额（未到账不得参与分配）。",
    "ASSET_DEBTOR_MISSING": "填写标的物归属的被执行人姓名或单位全称。",
    "ASSET_REMAINDER_UNCONFIRMED": "在「执行标的物」中明确该标的物剩余款项是否并入普通分配资金池。",
    "ASSET_EXPENSE_OVER": "核对标的物处置费用与实际到账金额，费用不得高于到账金额。",
    "ASSET_RECEIVED_OVER_DISPOSAL": "核实实际到账金额是否包含其他款项。",
    "ASSET_OWNERSHIP_UNKNOWN": "核实标的物权属状况（单独财产、共同财产或第三人担保财产），不得在权属不明时分配。",
    "ASSET_CO_OWNED_UNCONFIRMED": "共同财产/共有财产不得自动按全部份额分配：请先核实共有份额及分割方案，并在标的物中确认已核实。",
    "ASSET_CASE_NOT_FOUND": "核对标的物关联的执行案件编号，确保所关联案件已纳入本次核算任务。",
    "ASSET_CASE_DEBTOR_MISMATCH": "核对标的物关联案件与标的物归属被执行人是否一致，避免跨被执行人错误关联。",
    "LIABILITY_TYPE_UNKNOWN": "在「责任关系」中根据执行依据选择共同、连带、保证或单独责任。",
    "LIABILITY_UNVERIFIED": "核对执行依据后，点「确认责任关系已核对」。",
    "LIABILITY_UNCOVERED": "为未覆盖的被执行人补录责任关系（单独责任也要明确录入），否则不得合并分配。",
    "LIABILITY_INCOMPLETE": "检查责任关系中的被执行人姓名是否与案件一致。",
    "LIABILITY_GUARANTEE_INCOMPLETE": "保证关系须填写保证人、主债务人和责任限额。",
    "LIABILITY_GUARANTEE_MIXED": "保证人同时是本案被执行人，须分开处理或补充人工说明。",
    "LIABILITY_ASSET_SCOPE": "该标的物不在责任关系确认的责任财产范围内，请核对或调整责任财产范围。",
    "MIXED_DEBTORS": "不同被执行人的案件不得自动合并：请在「责任关系」中逐项录入并确认，或分开建任务核算。",
    "FUND_SOURCE_UNKNOWN": "来源不明的款项未参与分配：请核实到账来源并改为明确归属，或从本次到位款中剔除后重新核算。",
    "FUND_SOURCE_UNVERIFIED": "单一被执行人仅说明归属对象，不代表资金已核实：请在「人工复核 → 资金来源核实」或「输入执行款 → 资金来源明细」中核对到账金额、来源与归属后确认已核实。",
    "DUPLICATE_FUND_SOURCE": "检查是否存在普通到账与逐笔资金来源重复录入或同一回单录了两次，确认后删除重复项。",
    "FUND_DEBTOR_UNKNOWN": "为款项填写归属被执行人；归属不明的款项不参与分配。",
    "FUND_ASSET_MISMATCH": "核对资金来源关联的标的物编号、归属被执行人与金额，确保与标的物台账一致。",
    "UNATTRIBUTED_FUNDS": "先解决责任关系/款项归属的阻断项，滞留资金才会进入分配。",
    "FEE_OVER_POOL": "核对执行费、诉讼费是否高于可分配资金池。",
    "FEE_OVER_AMOUNT": "核对到位金额与执行费、诉讼费：费用不应超过到位款项。",
    "BASIS_ZERO": "检查分配基数；请确认各债权金钱债务、一般利息或加倍利息是否已录入完整。",
    "NON_DEFAULT_BASIS": "当前采用非默认分配基数，旧基数仅在当事人另有约定时选用，请确认并留存约定依据。",
    "LEGAL_PERSON_PROPORTIONAL_FORBIDDEN": "被执行人为企业法人（未进入破产）时应按查封、扣押、冻结先后顺序受偿，请改选「按执行措施先后顺序受偿」。",
    "MIXED_DEBTOR_TYPES": "任务混合了企业法人与自然人/其他组织，请核实是否应按主体类型拆分核算。",
    "OVER_ALLOCATED": "重新执行分配；若仍出现，请保留快照并联系技术支持核对引擎版本。",
    "UNALLOCATED": "确认未分配余额是否为待处理款项；如需分配请检查分配方式与费用设置。",
    "CLAIM_NOT_IN_DISTRIBUTION": "确认该债权是否应参与本次分配，或先把债权金额补录正确。",
    "ALLOC_EXCEEDS_CLAIM": "核对分配基数与优先受偿限额后重新分配。",
    "RECONCILIATION_MISMATCH": "资金闭合校验不一致，禁止导出；请立即停止使用并保留数据联系技术支持。",
    "RULE_UNCONFIRMED": "在「人工复核 → 适用规则」中逐项核对并勾选确认。",
    "RULE_UNDETERMINED": "补充规则判断所需事实（主体类型、优先权、清偿记录），或人工确认该规则不适用。",
    "ENGINE_WARNING": "按提示核对该债权的日期、利率与清偿记录。",
    "DISTRIBUTION_WARNING": "核对费用、基数与受偿顺序后重新分配。",
    "LPR_UNVERIFIED": "在「设置 → 计算口径」与官方公布的 LPR 核对后勾选。",
    "LPR_REQUIRED_UNVERIFIED": "本次有按 LPR 计息的债权：先核对 LPR 参数，再出正式文书。",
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

# 修改这些任务字段会使已完成的核算/复核失效（签名被清除，需重新核算与复核）
DATA_TASK_FIELDS = {
    "name",
    "debtor",
    "amount",
    "execution_fee",
    "other_fees",
    "mode",
    "basis",
    "fee_case_no",
    "fee_offsets",
    "priority_first",
    "cutoff",
    "note",
    "unknown_fund_amount",
    "fund_sources",
}


def _same_priority(old: Priority, new: Priority) -> bool:
    """比较两项优先权事实是否一致（用于判断人工核对痕迹能否保留）。"""
    return old.to_dict() | {"verified": None, "verification": None} == new.to_dict() | {
        "verified": None,
        "verification": None,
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
        self._last_funds: list[FundSource] = []
        self._last_common_amount: Decimal | None = None
        self._last_asset_mode: bool = False
        self._common_fund_verified: bool = False
        self._common_fund_verification: dict[str, Any] = {}
        self._common_fund_source_name: str = ""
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

    # ---------- 复核失效（数据变动后旧签名与旧结论作废） ----------
    def _invalidate_review(self, *, reason: str = "") -> None:
        """任务数据发生实质变化：清除人工复核签署，已复核/已导出的任务退回待复核。

        快照本身不可变，不会被改写；这里只保证当前任务不能沿用旧的「已复核」状态。
        """
        had_signoff = self.signoff is not None
        self.signoff = None
        if self.task is None:
            return
        if self.task.status in (STATUS_REVIEWED, STATUS_EXPORTED, STATUS_DRAFT) and self.task.snapshot_id:
            self.task.status = STATUS_COMPUTED if self.workflow is not None else STATUS_DRAFT
            self.repo.save_task(self.task)
        elif had_signoff:
            self.repo.save_task(self.task)

    def new_case(self, case_no: str, debtor: str = "", debtor_type: str = DEBTOR_NATURAL) -> Case:
        case = Case(
            id=new_entity_id("CASE"),
            case_no=case_no or "新案件",
            debtor=debtor,
            debtor_type=debtor_type,
            updated_at=datetime.now().isoformat(timespec="seconds"),
        )
        self.cases.append(case)
        self.selected_case_ids.add(case.id)
        self.repo.save_case(case)
        return case

    def save_case(self, case: Case) -> None:
        case.updated_at = datetime.now().isoformat(timespec="seconds")
        self.repo.save_case(case)
        self._invalidate_review()
        self.refresh()

    def delete_case(self, case_id: str) -> None:
        self.repo.delete_case(case_id)
        if self.task is not None and case_id in self.task.case_ids:
            self.task.case_ids = [cid for cid in self.task.case_ids if cid != case_id]
            self.repo.save_task(self.task, log=True)
        self._invalidate_review()
        self.refresh()

    def add_claim(self, case: Case, claim) -> None:
        case.updated_at = datetime.now().isoformat(timespec="seconds")
        case.claims.append(claim)
        self.repo.save_case(case)
        self._invalidate_review()

    def replace_claim(self, case: Case, index: int, claim) -> None:
        old = case.claims[index] if 0 <= index < len(case.claims) else None
        if old is not None and _same_priority(old.priority, claim.priority):
            # 优先权信息未改动时保留人工核对痕迹；任何字段变动都需要重新核对
            claim.priority.verified = old.priority.verified
            claim.priority.verification = dict(old.priority.verification or {})
        else:
            claim.priority.verified = False
            claim.priority.verification = {}
        case.updated_at = datetime.now().isoformat(timespec="seconds")
        case.claims[index] = claim
        self.repo.save_case(case)
        self._invalidate_review()

    def remove_claim(self, case: Case, index: int) -> None:
        case.updated_at = datetime.now().isoformat(timespec="seconds")
        del case.claims[index]
        self.repo.save_case(case)
        self._invalidate_review()

    # ---------- 核算任务 ----------
    def new_task(
        self,
        *,
        name: str = "",
        debtor: str = "",
        cutoff: date | None = None,
        amount: str = "0",
        note: str = "",
        entry_mode: str = "full",
    ) -> MobileTask:
        task = MobileTask(
            id=new_task_id(),
            name=name.strip(),
            debtor=debtor.strip(),
            cutoff=(cutoff or date.today()).isoformat(),
            amount=str(amount or "0"),
            note=note,
            entry_mode=entry_mode if entry_mode in ("quick", "full") else "full",
        )
        # P1 第二阶段：不再按被执行人姓名自动把案件纳入任务。
        # 同一被执行人的案件只在「选择已有案件」里作为候选展示，由承办人核对后勾选。
        self.repo.save_task(task, log=True)
        self.open_task(task.id)
        return self.task

    # ---------- 候选案件（仅检索展示，不自动纳入） ----------
    def candidate_cases(self, debtor: str = "", keyword: str = "") -> list[dict[str, Any]]:
        """按被执行人姓名/关键词检索候选案件，返回展示信息（案号、被执行人、申请执行人、余额、更新时间）。

        本方法只读，不会把任何案件加入任务；是否纳入由承办人逐一勾选。
        """
        target = (debtor or "").strip()
        keyword = (keyword or "").strip()
        in_task = set(self.task.case_ids) if self.task is not None else set()
        out: list[dict[str, Any]] = []
        lpr = None
        for case in self.cases:
            name = (case.debtor or "").strip()
            if target and name != target:
                continue
            haystack = " ".join([case.case_no, name, case.court, case.judgment_no] + [c.creditor for c in case.claims])
            if keyword and keyword not in haystack:
                continue
            if lpr is None:
                try:
                    lpr = self.repo.load_lpr()
                except Exception:
                    lpr = LprTable([])
            balance = None
            try:
                from ..core.settlement import compute_cases

                balance = sum((r.total_outstanding for r in compute_cases([case], self.cutoff, lpr)), Decimal("0"))
            except Exception:
                balance = None
            creditors = [c.creditor for c in case.claims if c.creditor]
            out.append(
                {
                    "id": case.id,
                    "case_no": case.case_no,
                    "debtor": name,
                    "creditors": "、".join(creditors) if creditors else "（未录入债权人）",
                    "claim_count": len(case.claims),
                    "balance": fmt(balance) if balance is not None else "—",
                    "balance_raw": str(balance) if balance is not None else "",
                    "updated_at": case.updated_at or "—",
                    "in_task": case.id in in_task,
                    "same_debtor_name": bool(target and name == target),
                }
            )
        out.sort(key=lambda r: r["case_no"])
        return out

    def same_name_warning(self, case_ids: list[str]) -> str:
        """勾选了多个同名被执行人的案件时提示核实是否同一主体。"""
        names = []
        for cid in case_ids:
            case = self.case(cid)
            if case and (case.debtor or "").strip():
                names.append(case.debtor.strip())
        dup = sorted({n for n in names if names.count(n) > 1})
        if dup:
            return (
                f"已勾选多个被执行人为「{'、'.join(dup)}」的案件：同名不等于同一主体，"
                "请核对身份证号/统一社会信用代码及执行依据后再纳入。"
            )
        return ""

    def add_cases_selected(self, case_ids: list[str]) -> int:
        """把承办人明确勾选的案件加入当前任务（不自动纳入其他同名案件）。"""
        if self.task is None:
            return 0
        valid = [cid for cid in case_ids if self.case(cid) is not None]
        before = set(self.task.case_ids)
        self.attach_cases(valid)
        added = [cid for cid in valid if cid not in before]
        if added:
            self.repo.log("勾选纳入候选案件", self.task.display_name, f"新增 {len(added)} 件")
        return len(added)

    def open_task(self, task_id: str) -> MobileTask | None:
        task = self.repo.get_task(task_id)
        if task is None:
            self.last_error = "任务不存在或已被删除"
            return None
        self.task = task
        self.signoff = None
        self.workflow = None
        self.last_request = None
        self._last_funds = []
        self._last_common_amount = None
        self._last_asset_mode = False
        self._common_fund_verified = bool(task.common_fund_verified)
        self._common_fund_verification = dict(task.common_fund_verification or {})
        self._common_fund_source_name = task.common_fund_source_name or ""
        self.refresh()
        self.selected_case_ids = {cid for cid in task.case_ids if any(c.id == cid for c in self.cases)}
        try:
            self.cutoff = date.fromisoformat(task.cutoff)
        except ValueError:
            self.cutoff = date.today()
        return task

    def save_task(self, *, log: bool = False, **changes: Any) -> MobileTask | None:
        """保存任务草稿：界面上的输入即时落盘，退出后可以接着编辑。

        修改会影响核算结果或文书内容的字段时，自动清除人工复核签署（旧签名不再有效），
        避免「改了数据仍沿用已复核状态」；修改普通到账金额或被执行人时，同时清除单笔普通到账核实状态。
        """
        if self.task is None:
            return None
        old_amount = self.task.amount
        old_debtor = (self.task.debtor or "").strip()
        data_changed = any(key in DATA_TASK_FIELDS for key in changes)
        for key, value in changes.items():
            if not hasattr(self.task, key):
                raise AttributeError(f"任务没有字段：{key}")
            if getattr(self.task, key) != value and key in DATA_TASK_FIELDS:
                data_changed = True
            setattr(self.task, key, value)
        amount_changed = False
        if "amount" in changes:
            try:
                amount_changed = q2(D(old_amount or "0")) != q2(D(self.task.amount or "0"))
            except Exception:
                amount_changed = str(old_amount) != str(self.task.amount)
        debtor_changed = "debtor" in changes and old_debtor != (self.task.debtor or "").strip()
        if amount_changed or debtor_changed:
            self.task.common_fund_verified = False
            self.task.common_fund_verification = {}
            self._common_fund_verified = False
            self._common_fund_verification = {}
        if data_changed:
            self._invalidate_review()
        self.repo.save_task(self.task, log=log)
        return self.task

    def close_task(self) -> None:
        self.task = None
        self.workflow = None
        self.last_request = None
        self._last_funds = []
        self._last_common_amount = None
        self._last_asset_mode = False
        self._common_fund_verified = False
        self._common_fund_verification = {}
        self._common_fund_source_name = ""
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
        changed = seen != list(self.task.case_ids)
        self.task.case_ids = seen
        if changed:
            self._invalidate_review()
        self.repo.save_task(self.task)
        self.selected_case_ids = set(seen)

    def detach_case(self, case_id: str) -> None:
        if self.task is None:
            return
        self.task.case_ids = [cid for cid in self.task.case_ids if cid != case_id]
        self._invalidate_review()
        self.repo.save_task(self.task)
        self.selected_case_ids.discard(case_id)

    # ---------- 执行标的物 ----------
    def task_assets(self) -> list[EnforcementAsset]:
        if self.task is None:
            return []
        wanted = list(self.task.asset_ids)
        assets = []
        for aid in wanted:
            asset = self.repo.get_asset(aid)
            if asset is not None:
                assets.append(asset)
        return assets

    def asset(self, asset_id: str) -> EnforcementAsset | None:
        return self.repo.get_asset(asset_id)

    def new_asset(
        self,
        asset_name: str,
        *,
        asset_type: str = ASSET_OTHER,
        debtor: str = "",
        status: str = ASSET_STATUS_UNKNOWN,
        disposal_amount: Decimal | str | None = None,
        actual_received_amount: Decimal | str | None = None,
        disposal_date: date | None = None,
        expense_items: list[dict] | None = None,
        remainder_to_common: bool | None = None,
        note: str = "",
        ownership_type: str = ASSET_OWNER_DEBTOR,
        owner_name: str = "",
        share_confirmed: bool = False,
        ownership_note: str = "",
        execution_case_ids: list[str] | None = None,
    ) -> EnforcementAsset | None:
        if self.task is None:
            self.last_error = "请先新建核算"
            return None
        asset = EnforcementAsset(
            asset_id=new_entity_id("AST"),
            asset_name=(asset_name or "").strip() or "未命名标的物",
            asset_type=asset_type if asset_type in ASSET_TYPE_LABELS else ASSET_OTHER,
            debtor=(debtor or "").strip() or self.task.debtor,
            disposal_amount=D(disposal_amount) if disposal_amount not in (None, "") else None,
            actual_received_amount=D(actual_received_amount) if actual_received_amount not in (None, "") else None,
            disposal_date=disposal_date,
            execution_case_ids=list(execution_case_ids or []),
            expense_items=[AssetExpense.from_dict(e) for e in (expense_items or [])],
            status=status if status in ASSET_STATUS_LABELS else ASSET_STATUS_UNKNOWN,
            remainder_to_common=remainder_to_common,
            note=note,
            ownership_type=ownership_type if ownership_type in ASSET_OWNER_LABELS else ASSET_OWNER_UNKNOWN,
            owner_name=(owner_name or "").strip(),
            share_confirmed=bool(share_confirmed),
            ownership_note=(ownership_note or "").strip(),
        )
        self.repo.save_asset(asset)
        self.task.asset_ids.append(asset.asset_id)
        self._invalidate_review()
        self.repo.save_task(self.task, log=True)
        return asset

    def save_asset(self, asset: EnforcementAsset) -> None:
        if self.task is None or asset.asset_id not in self.task.asset_ids:
            self.last_error = "标的物不属于当前任务"
            return
        asset.verified = False
        asset.verification = {}
        self.repo.save_asset(asset)
        self._invalidate_review()
        self.repo.save_task(self.task)

    def delete_asset(self, asset_id: str) -> None:
        if self.task is None:
            return
        self.task.asset_ids = [aid for aid in self.task.asset_ids if aid != asset_id]
        # 清理引用该标的物的优先权与责任财产范围，避免悬空引用
        for case in self.repo.list_cases():
            touched = False
            for claim in case.claims:
                if claim.priority.asset_id == asset_id:
                    claim.priority.asset_id = ""
                    claim.priority.verified = False
                    claim.priority.verification = {}
                    touched = True
            if touched:
                case.updated_at = datetime.now().isoformat(timespec="seconds")
                self.repo.save_case(case)
        relations = self.liabilities()
        changed = False
        for rel in relations:
            if asset_id in rel.asset_ids:
                rel.asset_ids = [a for a in rel.asset_ids if a != asset_id]
                rel.verified = False
                rel.verification = {}
                changed = True
        if changed:
            self.task.liabilities = [r.to_dict() for r in relations]
        # 清理资金来源对已删标的物的引用并清除核实状态
        sources = self.task_fund_sources()
        src_changed = False
        for src in sources:
            if src.asset_id == asset_id:
                src.asset_id = ""
                src.verified = False
                src.verification = {}
                src_changed = True
        if src_changed:
            self.task.fund_sources = [s.to_dict() for s in sources]
        self._invalidate_review()
        self.repo.save_task(self.task, log=True)
        self.repo.delete_asset(asset_id)
        self.refresh()

    def set_asset_remainder(self, asset_id: str, include: bool | None) -> EnforcementAsset | None:
        """明确标的物剩余款项是否并入普通分配资金池（None=未确认）。"""
        asset = self.repo.get_asset(asset_id)
        if asset is None or self.task is None or asset_id not in self.task.asset_ids:
            self.last_error = "标的物不存在"
            return None
        if asset.remainder_to_common != include:
            asset.remainder_to_common = include
            asset.verified = False
            asset.verification = {}
            self.repo.save_asset(asset)
            self._invalidate_review()
            self.repo.save_task(self.task)
        return asset

    def verify_asset(self, asset_id: str, actor: str, note: str = "") -> EnforcementAsset:
        """人工核对标的物权属、处置款与到账信息。

        核对前逐项校验必要信息；缺少到账金额、费用倒挂、归属不明、共同财产份额未确认、
        第三人担保未确认或剩余款项归属未确认时直接报错，不能靠点一下「已确认」绕过。
        """
        asset = self.repo.get_asset(asset_id)
        if asset is None or self.task is None or asset_id not in self.task.asset_ids:
            raise ValueError("标的物不存在或不属于当前任务")
        who = (actor or "").strip() or self.repo.get_setting("operator", "")
        if not who:
            raise ValueError("请填写核对人（可在「设置」中保存操作人）")
        if not (asset.asset_name or "").strip():
            raise ValueError("标的物名称不能为空")
        if not (asset.debtor or "").strip():
            raise ValueError("请先填写标的物归属的被执行人")
        if asset.ownership_type == ASSET_OWNER_UNKNOWN:
            raise ValueError("标的物权属不明，请先核实权属类型（单独财产/共同财产/第三人担保）后再确认")
        if asset.ownership_type == ASSET_OWNER_CO_OWNED and not asset.share_confirmed:
            raise ValueError("共同财产/共有财产须先人工核实共有份额及分割方案后，方可确认")
        if asset.ownership_type == ASSET_OWNER_THIRD_PARTY:
            if not asset.share_confirmed:
                raise ValueError("第三人提供担保财产须先人工核实担保合同、物保人及担保范围后，方可确认")
            if asset.remainder_to_common is True:
                raise ValueError("第三人担保财产清偿担保债权后的剩余款项归物保人所有，不得并入被执行人普通分配资金池")
        if asset.actual_received_amount is None and asset.status != ASSET_STATUS_FAILED:
            raise ValueError("请先填写实际到账金额（未到账的标的物不能参与本次分配）")
        if asset.actual_received_amount is not None and asset.expense_total > asset.actual_received_amount:
            raise ValueError("处置费用高于实际到账金额，请先核对费用")
        if (
            asset.ownership_type != ASSET_OWNER_THIRD_PARTY
            and asset.remainder_to_common is None
            and (asset.net_proceeds or ZERO) > ZERO
        ):
            raise ValueError("请先明确剩余款项是否并入普通分配资金池")
        asset.verified = True
        asset.verification = {
            "actor": who,
            "at": datetime.now().isoformat(timespec="seconds"),
            "note": (note or "").strip(),
        }
        self.repo.save_asset(asset)
        self.repo.log("核对执行标的物", f"{asset.asset_name}（{asset.asset_id}）", f"核对人 {who}；说明：{note or '无'}")
        self._invalidate_review()
        self.repo.save_task(self.task)
        return asset

    # ---------- 资金来源明细（多被执行人 / 逐笔核实） ----------
    def task_fund_sources(self) -> list[FundSource]:
        if self.task is None:
            return []
        out: list[FundSource] = []
        for raw in self.task.fund_sources or []:
            try:
                out.append(FundSource.from_dict(raw))
            except Exception:
                continue
        return out

    def add_fund_source(
        self,
        amount: Decimal | str,
        *,
        source_type: str = FUND_SOURCE_COMMON,
        debtor: str = "",
        asset_id: str = "",
        source_name: str = "",
        note: str = "",
        verified: bool = False,
    ) -> FundSource | None:
        if self.task is None:
            self.last_error = "请先新建核算"
            return None
        fund = FundSource(
            source_id=new_entity_id("FND"),
            source_type=source_type if source_type in FUND_SOURCE_LABELS else FUND_SOURCE_UNKNOWN,
            amount=D(amount),
            asset_id=(asset_id or "").strip(),
            debtor=(debtor or "").strip(),
            source_name=(source_name or "").strip(),
            note=(note or "").strip(),
            verified=bool(verified) if source_type != FUND_SOURCE_UNKNOWN else False,
        )
        self.task.fund_sources = [dict(x) for x in self.task.fund_sources] + [fund.to_dict()]
        self._invalidate_review()
        self.repo.save_task(self.task, log=True)
        return fund

    def save_fund_source(self, fund: FundSource) -> None:
        if self.task is None:
            self.last_error = "请先新建核算"
            return
        fund.verified = False
        fund.verification = {}
        existing = self.task_fund_sources()
        found = False
        updated: list[dict[str, Any]] = []
        for item in existing:
            if item.source_id == fund.source_id:
                updated.append(fund.to_dict())
                found = True
            else:
                updated.append(item.to_dict())
        if not found:
            updated.append(fund.to_dict())
        self.task.fund_sources = updated
        self._invalidate_review()
        self.repo.save_task(self.task, log=True)

    def remove_fund_source(self, source_id: str) -> None:
        if self.task is None:
            return
        self.task.fund_sources = [x for x in self.task.fund_sources if x.get("source_id") != source_id]
        self._invalidate_review()
        self.repo.save_task(self.task, log=True)

    def common_fund_mode(self) -> str:
        """普通到账款录入方式：存在逐笔普通资金明细时为 'itemized'，否则为 'single'（两种方式互斥，不叠加）。"""
        if self.itemized_common_total() > ZERO:
            return "itemized"
        return "single"

    def itemized_common_total(self) -> Decimal:
        """逐笔资金来源明细中普通到账款（source_type == common）的金额合计。"""
        return q2(
            sum(
                (s.amount for s in self.task_fund_sources() if s.source_type == FUND_SOURCE_COMMON and s.amount > ZERO),
                ZERO,
            )
        )

    def itemized_unknown_total(self) -> Decimal:
        """逐笔资金来源明细中来源不明款（source_type == unknown）的金额合计。"""
        return q2(
            sum(
                (s.amount for s in self.task_fund_sources() if s.source_type == FUND_SOURCE_UNKNOWN and s.amount > ZERO),
                ZERO,
            )
        )

    def common_fund_conflict(
        self,
        common_amount: Decimal | str | None,
        unknown_amount: Decimal | str | None = None,
    ) -> str:
        """检测快捷输入框与逐笔资金来源明细是否存在冲突输入（两种方式互斥，绝不叠加）。"""
        common_in = q2(D(common_amount)) if common_amount not in (None, "") else ZERO
        itemized_common = self.itemized_common_total()
        if itemized_common > ZERO and common_in > ZERO and common_in != itemized_common:
            return (
                f"普通到账金额（{common_in} 元）与逐笔资金来源中的普通资金合计（{itemized_common} 元）不一致："
                "普通到账金额与逐笔资金来源为互斥录入方式，不得叠加。请将普通到账金额填 0（以逐笔明细为准），"
                "或删除普通类逐笔明细后改用单笔录入。"
            )
        if unknown_amount is None and self.task is not None:
            unknown_amount = self.task.unknown_fund_amount or "0"
        unknown_in = q2(D(unknown_amount)) if unknown_amount not in (None, "") else ZERO
        itemized_unknown = self.itemized_unknown_total()
        if itemized_unknown > ZERO and unknown_in > ZERO and unknown_in != itemized_unknown:
            return (
                f"来源不明款快捷金额（{unknown_in} 元）与逐笔资金来源中的来源不明合计（{itemized_unknown} 元）不一致："
                "两种录入方式互斥，不得叠加，请将快捷栏清零后以逐笔明细为准。"
            )
        return ""

    def _is_common_fund_verified(self, amount: Decimal, debtor: str) -> bool:
        """检查单笔普通到账款是否已经人工核实（单一被执行人绝不自动视为已核实）。"""
        verified = bool(self.task.common_fund_verified) if self.task is not None else bool(self._common_fund_verified)
        if not verified:
            return False
        ver = (self.task.common_fund_verification if self.task is not None else self._common_fund_verification) or {}
        if not (ver.get("actor") or "").strip():
            return False
        if ver.get("amount") not in (None, ""):
            if q2(D(ver["amount"])) != q2(amount):
                return False
        if (ver.get("debtor") or "").strip() != (debtor or "").strip():
            return False
        return True

    def _active_common_fund_amount(self) -> Decimal:
        if self.common_fund_mode() == "itemized":
            return ZERO
        if self._last_common_amount is not None:
            return q2(self._last_common_amount)
        if self.task is not None:
            return q2(D(self.task.amount or "0"))
        return ZERO

    def _active_common_fund_debtor(self, cases: list | None = None) -> str:
        task_cases = list(cases) if cases is not None else (self.workflow.cases if self.workflow is not None else self.task_cases())
        debtor_names = self._task_debtor_names(task_cases)
        if self.task is not None and (self.task.debtor or "").strip():
            return self.task.debtor.strip()
        if len(debtor_names) == 1:
            return debtor_names[0]
        return ""

    def needs_common_fund_verification(self) -> bool:
        """当前是否存在尚未经人工核实的单笔普通到账款（F-COMMON）。"""
        if self.common_fund_mode() != "single":
            return False
        amount = self._active_common_fund_amount()
        if amount <= ZERO:
            return False
        debtor = self._active_common_fund_debtor()
        return not self._is_common_fund_verified(amount, debtor)

    def common_fund_status(self) -> dict[str, Any]:
        """返回当前资金来源核实摘要，供复核页与快速计算页展示。"""
        mode = self.common_fund_mode()
        itemized = self.task_fund_sources()
        amount = self._active_common_fund_amount()
        debtor = self._active_common_fund_debtor()
        ver = (self.task.common_fund_verification if self.task is not None else self._common_fund_verification) or {}
        source_name = (self.task.common_fund_source_name if self.task is not None else self._common_fund_source_name) or ""
        return {
            "mode": mode,
            "amount": amount,
            "debtor": debtor,
            "verified": self._is_common_fund_verified(amount, debtor) if mode == "single" and amount > ZERO else False,
            "verification": dict(ver),
            "source_name": source_name,
            "itemized_count": len(itemized),
            "itemized_unverified": sum(1 for item in itemized if not item.verified),
        }

    def _rerun_current_workflow(self) -> None:
        """核实资金或标的物后立即刷新当前工作流与复核阻断列表（不改变分配金额）。"""
        if self.workflow is None or self.last_request is None:
            return
        facts = {"lpr_verified": self.repo.get_setting("lpr_verified") == "1"}
        if self.task is not None:
            facts.update(self.task.facts_bool())
        elif self._facts:
            facts.update({k: v for k, v in self._facts.items() if k != "lpr_verified"})
        else:
            facts.update({item["field"]: None for item in KEY_FACTS})
        wf = self._run(self.workflow.cases, self.cutoff, facts, request=self.last_request)
        if wf is not None:
            self.workflow = wf
            if self.task is not None:
                self.task.review_open = self.pending_review_total()
                self.repo.save_task(self.task)

    def verify_common_fund(self, actor: str, note: str = "", source_name: str = "") -> FundSource:
        """人工核实单笔普通到账执行款（资金归属与资金核实分离：单一被执行人也必须显式核实）。"""
        if self.common_fund_mode() == "itemized":
            raise ValueError("当前已采用逐笔资金来源明细，请在「资金来源明细」中逐笔核实，不能整笔核实")
        amount = self._active_common_fund_amount()
        if amount <= ZERO:
            raise ValueError("当前普通到账金额为 0，无需核实单笔普通到账款")
        who = (actor or "").strip() or self.repo.get_setting("operator", "")
        if not who:
            raise ValueError("请填写核对人（可在「设置」中保存操作人）")
        task_cases = self.workflow.cases if self.workflow is not None else self.task_cases()
        debtor_names = self._task_debtor_names(task_cases)
        if len(debtor_names) > 1:
            raise ValueError("多被执行人任务须在「资金来源明细」中逐笔登记对应被执行人并分别核实，不能整笔核实")
        debtor = self._active_common_fund_debtor(task_cases)
        if not debtor:
            raise ValueError("请先填写该笔资金对应的被执行人")
        desc = (source_name or "").strip() or (
            self.task.common_fund_source_name if self.task is not None else self._common_fund_source_name
        ) or "普通到账执行款（已核实）"
        ver = {
            "actor": who,
            "at": datetime.now().isoformat(timespec="seconds"),
            "note": (note or "").strip(),
            "amount": str(amount),
            "debtor": debtor,
            "source_name": desc,
        }
        self._common_fund_verified = True
        self._common_fund_verification = dict(ver)
        self._common_fund_source_name = desc
        if self.task is not None:
            self.task.common_fund_verified = True
            self.task.common_fund_verification = dict(ver)
            self.task.common_fund_source_name = desc
        self.repo.log(
            "核实资金来源",
            f"F-COMMON（{debtor} / {amount} 元）",
            f"核对人 {who}；来源 {desc}；说明：{note or '无'}",
        )
        self._invalidate_review()
        if self.task is not None:
            self.repo.save_task(self.task, log=True)
        self._rerun_current_workflow()
        return FundSource(
            source_id="F-COMMON",
            source_type=FUND_SOURCE_COMMON,
            amount=amount,
            debtor=debtor,
            source_name=desc,
            verified=True,
            verification=dict(ver),
            note=(note or "").strip() or "经人工核实的普通到账/扣划款项",
        )

    def verify_fund_source(self, source_id: str, actor: str, note: str = "") -> FundSource:
        """人工核实单笔资金来源（金额、来源、对应被执行人、对应标的物）。"""
        if source_id == "F-COMMON":
            return self.verify_common_fund(actor, note)
        if self.task is None:
            raise ValueError("请先新建核算")
        sources = self.task_fund_sources()
        fund = next((s for s in sources if s.source_id == source_id), None)
        if fund is None:
            raise ValueError("资金来源记录不存在")
        who = (actor or "").strip() or self.repo.get_setting("operator", "")
        if not who:
            raise ValueError("请填写核对人（可在「设置」中保存操作人）")
        if fund.source_type == FUND_SOURCE_UNKNOWN:
            raise ValueError("来源或归属不明的款项不得标记为已核实，请先核实并修改来源类型与归属被执行人")
        if fund.amount <= ZERO:
            raise ValueError("资金金额必须大于 0")
        if not (fund.debtor or "").strip():
            raise ValueError("请先填写该笔资金对应的被执行人")
        if fund.source_type == FUND_SOURCE_ASSET or fund.asset_id:
            asset = self.repo.get_asset(fund.asset_id) if fund.asset_id else None
            if asset is None or fund.asset_id not in self.task.asset_ids:
                raise ValueError("资金来源关联的标的物不在本次任务中，请先核对")
            if asset.debtor and fund.debtor != asset.debtor and asset.ownership_type != ASSET_OWNER_THIRD_PARTY:
                raise ValueError(f"资金归属被执行人「{fund.debtor}」与标的物归属「{asset.debtor}」不一致")
            if fund.source_type == FUND_SOURCE_ASSET and asset.actual_received_amount is not None:
                if q2(fund.amount) != q2(asset.actual_received_amount):
                    raise ValueError("标的物处置款金额与标的物实际到账金额不一致，请先核对")
        fund.verified = True
        fund.verification = {
            "actor": who,
            "at": datetime.now().isoformat(timespec="seconds"),
            "note": (note or "").strip(),
        }
        self.task.fund_sources = [fund.to_dict() if s.source_id == fund.source_id else s.to_dict() for s in sources]
        self.repo.log(
            "核实资金来源",
            f"{fund.source_id}（{fund.debtor} / {fund.amount} 元）",
            f"核对人 {who}；来源 {fund.source_name or fund.type_label}；说明：{note or '无'}",
        )
        self._invalidate_review()
        self.repo.save_task(self.task, log=True)
        self._rerun_current_workflow()
        return fund

    # ---------- 多被执行人责任关系 ----------
    def liabilities(self) -> list[LiabilityRelation]:
        if self.task is None:
            return []
        out = []
        for raw in self.task.liabilities or []:
            try:
                out.append(LiabilityRelation.from_dict(raw))
            except Exception:
                continue
        return out

    def add_liability(
        self,
        liability_type: str,
        debtors: list[str],
        *,
        principal_debtor: str = "",
        basis: str = "",
        scope_note: str = "",
        limit_amount: Decimal | str | None = None,
        asset_ids: list[str] | None = None,
        note: str = "",
    ) -> LiabilityRelation | None:
        if self.task is None:
            self.last_error = "请先新建核算"
            return None
        relation = LiabilityRelation(
            id=new_entity_id("LIA"),
            liability_type=liability_type if liability_type in LIABILITY_LABELS else LIABILITY_UNKNOWN,
            debtors=[d for d in debtors if (d or "").strip()],
            principal_debtor=principal_debtor,
            basis=basis,
            scope_note=scope_note,
            limit_amount=D(limit_amount) if limit_amount not in (None, "") else None,
            asset_ids=list(asset_ids or []),
            note=note,
        )
        self.task.liabilities = [dict(x) for x in self.task.liabilities] + [relation.to_dict()]
        self._invalidate_review()
        self.repo.save_task(self.task, log=True)
        return relation

    def remove_liability(self, relation_id: str) -> None:
        if self.task is None:
            return
        self.task.liabilities = [x for x in self.task.liabilities if x.get("id") != relation_id]
        self._invalidate_review()
        self.repo.save_task(self.task, log=True)

    def verify_liability(self, relation_id: str, actor: str, note: str = "") -> LiabilityRelation:
        """人工核对责任关系：须信息完整且确认人明确，否则不能标记为已核对。"""
        if self.task is None:
            raise ValueError("请先新建核算")
        relation = next((r for r in self.liabilities() if r.id == relation_id), None)
        if relation is None:
            raise ValueError("责任关系不存在")
        who = (actor or "").strip() or self.repo.get_setting("operator", "")
        if not who:
            raise ValueError("请填写核对人")
        if relation.liability_type == LIABILITY_UNKNOWN:
            raise ValueError("请先根据执行依据选择责任类型（共同/连带/保证/单独）")
        if not relation.debtors:
            raise ValueError("请填写承担责任的被执行人")
        if relation.liability_type in (LIABILITY_JOINT, LIABILITY_JOINT_SEVERAL, LIABILITY_SOLE) and len(relation.debtors) < 2:
            raise ValueError("共同/连带/单独责任关系至少涉及两名被执行人（单人为一般情形，无需建立关系）")
        if relation.liability_type == LIABILITY_GUARANTEE:
            if not relation.principal_debtor:
                raise ValueError("保证关系须填写主债务人")
            if relation.limit_amount is None:
                raise ValueError("保证关系须填写责任限额")
        if not (relation.basis or "").strip():
            raise ValueError("请填写执行依据（共同执行依据文号或判决/调解书案号）")
        relation.verified = True
        relation.verification = {"actor": who, "at": datetime.now().isoformat(timespec="seconds"), "note": (note or "").strip()}
        self.task.liabilities = [relation.to_dict() if r.id == relation.id else r.to_dict() for r in self.liabilities()]
        self.repo.log(
            "核对责任关系",
            f"{relation.type_label}：{'、'.join(relation.debtors)}",
            f"核对人 {who}；执行依据 {relation.basis}；说明：{note or '无'}",
        )
        self._invalidate_review()
        self.repo.save_task(self.task, log=True)
        return relation

    # ---------- 优先权人工核对 ----------
    def verify_priority(self, case_id: str, claim_index: int, actor: str, note: str = "") -> Priority:
        """人工核对优先权（类型、标的物、主体、归属、顺位、登记、限额、权利范围）。必要信息缺失或冲突时拒绝确认。"""
        case = self.case(case_id)
        if case is None or claim_index < 0 or claim_index >= len(case.claims):
            raise ValueError("债权不存在")
        claim = case.claims[claim_index]
        p = claim.priority
        if p.is_none:
            raise ValueError("该债权未设置优先权")
        who = (actor or "").strip() or self.repo.get_setting("operator", "")
        if not who:
            raise ValueError("请填写核对人")
        if not p.asset_id:
            raise ValueError("请先选择优先权对应的执行标的物")
        asset = self.repo.get_asset(p.asset_id)
        if asset is None or (self.task and p.asset_id not in self.task.asset_ids):
            raise ValueError("优先权关联的标的物不在本次任务中，请重新选择")
        if p.holder and p.holder.strip() != (claim.creditor or "").strip():
            raise ValueError(f"优先权主体「{p.holder}」与申请执行人「{claim.creditor}」不一致，请核实")
        if p.secured_amount is None:
            raise ValueError("请先填写优先受偿限额")
        if p.rank is None:
            raise ValueError("请先填写优先顺位（第几顺位）")
        if p.type in ("mortgage", "pledge") and p.registered is None:
            raise ValueError("请先选择该抵押权/质权是否已办理登记")
        if not (p.scope or "").strip():
            raise ValueError("请先填写优先权权利范围（担保范围/工程款范围）")
        case_debtor = (case.debtor or "").strip()
        asset_debtor = (asset.debtor or "").strip()
        if asset.ownership_type == ASSET_OWNER_THIRD_PARTY or p.third_party_security:
            if not (asset.ownership_type == ASSET_OWNER_THIRD_PARTY and asset.verified and asset.share_confirmed):
                raise ValueError("该优先权涉及第三人提供担保，请先在执行标的物中核实担保合同、物保人及担保范围并确认标的物")
        elif case_debtor and asset_debtor and case_debtor != asset_debtor:
            from ..core.asset_distribution import _debtors_linked_for_asset

            if not _debtors_linked_for_asset(asset_debtor, case_debtor, asset.asset_id, self.liabilities()):
                raise ValueError(
                    f"案件被执行人「{case_debtor}」与标的物归属「{asset_debtor}」不一致，"
                    "且无经核实的共同/连带/担保关系，不能确认该优先权关联"
                )
        p.verified = True
        p.verification = {"actor": who, "at": datetime.now().isoformat(timespec="seconds"), "note": (note or "").strip()}
        case.updated_at = datetime.now().isoformat(timespec="seconds")
        self.repo.save_case(case)
        self.repo.log(
            "核对优先权",
            f"{case.case_no} / {claim.creditor}",
            f"核对人 {who}；标的物 {p.asset_id}；顺位 {p.rank}；限额 {p.secured_amount}；说明：{note or '无'}",
        )
        self._invalidate_review()
        if self.task is not None:
            self.repo.save_task(self.task)
        return p

    def _sync_task_cases(self, task_case_ids: list[str]) -> None:
        """内部：同步当前任务已勾选案件到 selected_case_ids。"""
        self.selected_case_ids = set(task_case_ids)

    def copy_cases_from_task(
        self,
        task_id: str,
        *,
        with_payments: bool = False,
        with_rates: bool = False,
        with_priority: bool = False,
        with_assets: bool = False,
        with_liabilities: bool = False,
        note: str = "",
    ) -> tuple[int, int, list[str]]:
        """从历史任务复制案件与债权到当前任务。

        默认只复制案件基本信息与债权本金/费用：历史清偿、利率分段、优先权、标的物、
        责任关系属于专业判断，必须由用户明确选择是否带过来，避免把旧核算结果当新结果。
        每个新案件都记录来源任务 ID、复制时间、来源版本；新案件与新债权一律生成新 ID，
        原始历史任务及其案件、标的物不被修改。
        """
        source = self.repo.get_task(task_id)
        if source is None:
            self.last_error = "要复制的历史任务不存在"
            return 0, 0, []
        if self.task is None:
            self.last_error = "请先新建核算"
            return 0, 0, []
        if source.id == self.task.id:
            self.last_error = "不能从当前任务自身复制"
            return 0, 0, []
        warnings: list[str] = []
        if with_payments:
            warnings.append("已复制历史清偿记录：请核对是否已在本案中实际发生，避免重复计算。")
        if with_rates:
            warnings.append("已复制利率分段：请核对判决主文与起算日是否仍适用。")
        if with_priority:
            warnings.append("已复制优先权信息：请核对担保物、顺位、登记与优先受偿限额是否有变化，并重新核对确认。")
        if with_assets:
            warnings.append("已复制执行标的物：请核对处置金额、实际到账与剩余款项归属是否仍适用于本次分配。")
        if with_liabilities:
            warnings.append("已复制责任关系：请核对执行依据与责任范围是否变化，并重新核对确认。")
        warnings.append(
            f"新任务截止日为 {self.task.cutoff}，旧任务（{source.display_name}，截止 {source.cutoff}）的结果与分配比例不会带入。"
        )
        warnings.append("旧数据是否需要更新：请逐项核对历史任务的截止日、清偿记录、利率、优先权、标的物与责任关系是否仍适用于本次分配。")
        if not (note or "").strip():
            note = ""

        # 复制标的物（可选）：生成新 asset_id，并建立旧→新映射供优先权重新关联
        asset_map: dict[str, str] = {}
        copied_assets = 0
        if with_assets:
            for old_id in source.asset_ids:
                old_asset = self.repo.get_asset(old_id)
                if old_asset is None:
                    continue
                new_asset = EnforcementAsset.from_dict(
                    {
                        **old_asset.to_dict(),
                        "asset_id": new_entity_id("AST"),
                        "verified": False,
                        "share_confirmed": False,
                        "verification": {},
                        "note": f"复制自任务 {source.id}（{source.display_name}）于 {datetime.now().isoformat(timespec='seconds')}",
                    }
                )
                self.repo.save_asset(new_asset)
                self.task.asset_ids.append(new_asset.asset_id)
                asset_map[old_id] = new_asset.asset_id
                copied_assets += 1

        new_cases = 0
        new_claims = 0
        added_ids: list[str] = []
        now = datetime.now().isoformat(timespec="seconds")
        source_version = f"{source.updated_at or source.created_at}#{source.snapshot_id or 'no-snapshot'}"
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
                note=note or f"从任务 {source.display_name}（{source.id}）复制于 {now}",
                copied_from_task_id=source.id,
                copied_at=now,
                copied_from_version=source_version,
                updated_at=now,
            )
            for claim in old.claims:
                priority = copy.deepcopy(claim.priority) if with_priority else Priority()
                if with_priority:
                    old_asset_id = priority.asset_id
                    priority.asset_id = asset_map.get(old_asset_id, "")
                    # 复制过来的优先权必须重新人工核对，不能沿用旧任务的核对状态
                    priority.verified = False
                    priority.verification = {}
                    if old_asset_id and not priority.asset_id:
                        warnings.append(
                            f"债权「{claim.creditor}」的优先权原关联标的物未复制，已清空标的物关联，请重新选择。"
                        )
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
                        priority=priority,
                        note=claim.note,
                        interest_base_fixed=claim.interest_base_fixed if with_rates else False,
                    )
                )
                new_claims += 1
            self.repo.save_case(case)
            new_cases += 1
            added_ids.append(case.id)

        copied_relations = 0
        if with_liabilities and source.liabilities:
            for raw in source.liabilities:
                try:
                    rel = LiabilityRelation.from_dict(raw)
                except Exception:
                    continue
                if asset_map and rel.asset_ids:
                    rel.asset_ids = [asset_map[a] for a in rel.asset_ids if a in asset_map]
                rel.id = new_entity_id("LIA")
                rel.verified = False
                rel.verification = {}
                rel.note = note or f"复制自任务 {source.id} 于 {now}"
                self.task.liabilities = [dict(x) for x in self.task.liabilities] + [rel.to_dict()]
                copied_relations += 1

        if added_ids:
            self.attach_cases(added_ids)
        if copied_assets or copied_relations or added_ids:
            self._invalidate_review()
            self.repo.save_task(self.task)
        self.refresh()
        self.repo.log(
            "从历史任务复制案件",
            source.display_name,
            f"来源任务 {source.id}；案件 {new_cases}，债权 {new_claims}，标的物 {copied_assets}，责任关系 {copied_relations}",
        )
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
    def _fund_sources_for(
        self,
        amount: Decimal | str | None,
        *,
        cases: list | None = None,
    ) -> tuple[list[FundSource], Decimal, Decimal]:
        """构造本次到位款的非标的物来源（逐笔资金来源明细 / 单笔普通到账 / 来源不明）。

        两种普通到账录入方式互斥，绝不重复计入：
        - 若 task.fund_sources 中存在 source_type == common 的逐笔明细，则普通到账完全以逐笔明细为准，
          不再追加 F-COMMON，绝不与快捷普通到账金额叠加；
        - 若无逐笔普通明细且 amount > 0，则生成单笔 F-COMMON；
        - 资金归属与资金核实严格分离：单一被执行人仅明确归属对象（debtor），绝不自动标记 verified=True，
          必须经人工调用 verify_common_fund / verify_fund_source 核实后方可进入正式分配。
        - 若 task.fund_sources 中存在 source_type == unknown 的逐笔明细，同样不再叠加 task.unknown_fund_amount。
        """
        sources: list[FundSource] = []
        common_gross = ZERO
        unknown_gross = ZERO
        task_cases = list(cases) if cases is not None else self.task_cases()
        debtor_names = self._task_debtor_names(task_cases)
        multi_debtor = len(debtor_names) > 1
        has_itemized_common = False
        has_itemized_unknown = False

        if self.task is not None:
            for item in self.task_fund_sources():
                if item.amount <= ZERO:
                    continue
                sources.append(item)
                if item.source_type == FUND_SOURCE_COMMON:
                    has_itemized_common = True
                    common_gross = q2(common_gross + item.amount)
                elif item.source_type == FUND_SOURCE_UNKNOWN:
                    has_itemized_unknown = True
                    unknown_gross = q2(unknown_gross + item.amount)

        common_amount = q2(D(amount)) if amount not in (None, "") else ZERO
        if not has_itemized_common and common_amount > ZERO:
            task_debtor = (
                (self.task.debtor or "").strip()
                if self.task is not None and (self.task.debtor or "").strip()
                else (debtor_names[0] if len(debtor_names) == 1 else "")
            )
            # 资金归属与资金核实分离：单一被执行人绝不自动标记已核实
            verified_common = False if multi_debtor else self._is_common_fund_verified(common_amount, task_debtor)
            ver_record = (
                dict(self.task.common_fund_verification or {})
                if self.task is not None
                else dict(self._common_fund_verification or {})
            )
            source_desc = (
                (self.task.common_fund_source_name or "").strip()
                if self.task is not None
                else (self._common_fund_source_name or "").strip()
            )
            if multi_debtor:
                default_name = "普通到账款项（多被执行人待逐笔核实归属）"
                default_note = "多被执行人任务须在资金来源明细中逐笔核实归属被执行人"
            elif verified_common:
                default_name = source_desc or "普通到账执行款（已核实）"
                default_note = (ver_record.get("note") or "").strip() or "经人工核实的普通到账/扣划款项"
            else:
                default_name = source_desc or "普通到账执行款（待核实）"
                default_note = "归属已登记但尚未人工核实，仅作草稿试算，核实后方可正式分配"
            sources.append(
                FundSource(
                    source_id="F-COMMON",
                    source_type=FUND_SOURCE_COMMON,
                    amount=common_amount,
                    debtor=task_debtor,
                    source_name=default_name,
                    verified=verified_common,
                    verification=ver_record if verified_common else {},
                    note=default_note,
                )
            )
            common_gross = q2(common_gross + common_amount)

        if self.task is not None and not has_itemized_unknown:
            unknown = q2(D(self.task.unknown_fund_amount or "0"))
            if unknown > ZERO:
                sources.append(
                    FundSource(
                        source_id="F-UNKNOWN",
                        source_type=FUND_SOURCE_UNKNOWN,
                        amount=unknown,
                        source_name="来源/归属尚未明确的款项",
                        verified=False,
                        note="来源尚未明确",
                    )
                )
                unknown_gross = q2(unknown_gross + unknown)

        return sources, common_gross, unknown_gross

    def fund_totals_summary(
        self,
        common_amount: Decimal | str | None = None,
        *,
        cases: list | None = None,
        assets: list | None = None,
    ) -> dict[str, Decimal]:
        """统一资金总额口径（界面校验与分配引擎共用，杜绝重复计算）。"""
        raw_amount = common_amount if common_amount is not None else (self.task.amount if self.task is not None else "0")
        asset_list = list(assets) if assets is not None else (self.task_assets() if self.task is not None else [])
        _sources, common_gross, unknown_gross = self._fund_sources_for(raw_amount, cases=cases)
        asset_gross = q2(sum(((a.actual_received_amount or ZERO) for a in asset_list), ZERO))
        asset_expenses = q2(
            sum(
                (
                    min(a.expense_total, a.actual_received_amount)
                    if a.actual_received_amount is not None
                    else ZERO
                    for a in asset_list
                ),
                ZERO,
            )
        )
        asset_net = q2(sum(((a.net_proceeds or ZERO) for a in asset_list), ZERO))
        confirmed_gross = q2(common_gross + asset_gross)
        confirmed_available = q2(common_gross + asset_net)
        gross_funds = q2(common_gross + asset_gross + unknown_gross)
        return {
            "common_gross": common_gross,
            "asset_gross": asset_gross,
            "asset_expenses": asset_expenses,
            "asset_net": asset_net,
            "unknown_gross": unknown_gross,
            "confirmed_gross": confirmed_gross,
            "confirmed_available": confirmed_available,
            "gross_funds": gross_funds,
        }

    def confirmed_available_funds(self, common_amount: Decimal | str | None = None) -> Decimal:
        """本次已确认可分配资金净额（普通到账款 + 明确来源款项 + 标的物净处置款，不含来源不明款）。"""
        return self.fund_totals_summary(common_amount)["confirmed_available"]

    def _task_debtor_names(self, cases: list) -> list[str]:
        names: list[str] = []
        for c in cases:
            name = (c.debtor or "").strip()
            if name and name not in names:
                names.append(name)
        for a in self.task_assets():
            if a.ownership_type == ASSET_OWNER_THIRD_PARTY and a.verified and a.share_confirmed:
                continue
            name = (a.debtor or "").strip()
            if name and name not in names:
                names.append(name)
        if self.task is not None:
            for src in self.task_fund_sources():
                if src.source_type == FUND_SOURCE_UNKNOWN:
                    continue
                name = (src.debtor or "").strip()
                if name and name not in names:
                    names.append(name)
            for rel in self.liabilities():
                for name in list(rel.debtors) + ([rel.principal_debtor] if rel.principal_debtor else []):
                    if name and name not in names:
                        names.append(name)
        return names

    def _needs_asset_mode(self, cases: list, assets: list, relations: list) -> bool:
        """是否需要走多标的物/分池/分组分配模式（否则保持原单池分配行为）。"""
        if assets or relations:
            return True
        if self.task is not None and self.task_fund_sources():
            return True
        unknown = D(self.task.unknown_fund_amount or "0") if self.task is not None else ZERO
        if unknown > ZERO:
            return True
        if any(not claim.priority.is_none for c in cases for claim in c.claims):
            # 存在优先权的债权必须按标的物分池核算：未关联标的物的优先权不得优先受偿
            return True
        return len(self._task_debtor_names(cases)) > 1

    def is_asset_mode(self) -> bool:
        """当前任务是否处于资产/标的物分配模式（供界面同步优先权开关与说明）。"""
        cases = self.workflow.cases if self.workflow is not None else self.task_cases()
        assets = self.task_assets() if self.task is not None else []
        relations = self.liabilities() if self.task is not None else []
        return self._needs_asset_mode(cases, assets, relations)

    def compute(
        self,
        cutoff: date,
        facts_extra: dict | None = None,
        case_ids: list[str] | None = None,
    ):
        self.cutoff = cutoff
        self.signoff = None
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
        self._last_funds = []
        self._last_common_amount = None
        self._last_asset_mode = False
        if self.task is not None:
            self.task.cutoff = cutoff.isoformat()
            self.task.status = STATUS_COMPUTED
            self.task.review_open = self.pending_review_total()
            self.repo.save_task(self.task)
        return self.workflow

    def _run(
        self,
        cases: list,
        cutoff: date,
        facts: dict,
        request: DistributionRequest | None,
        funds: list | None = None,
        assets: list | None = None,
        liabilities: list | None = None,
        use_asset_engine: bool | None = None,
    ):
        task_assets = list(assets) if assets is not None else (self.task_assets() if self.task is not None else [])
        relations = list(liabilities) if liabilities is not None else (self.liabilities() if self.task is not None else [])
        asset_engine = (
            use_asset_engine
            if use_asset_engine is not None
            else (self._needs_asset_mode(cases, task_assets, relations) if request is not None else False)
        )
        if funds is None:
            if request is not None:
                raw_common = (
                    self._last_common_amount
                    if self._last_common_amount is not None
                    else (self.task.amount if self.task is not None else request.amount)
                )
                rebuilt, _c, _u = self._fund_sources_for(raw_common, cases=cases)
                funds = rebuilt
                self._last_funds = list(rebuilt)
            else:
                funds = []
        meta: dict[str, Any] = {
            "platform": "android",
            "operator": self.repo.get_setting("operator", ""),
        }
        if self.task is not None:
            meta["task_id"] = self.task.id
            meta["task_name"] = self.task.display_name
            meta["key_facts"] = dict(self.task.facts)
            meta["entry_mode"] = self.task.entry_mode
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
                assets=task_assets,
                liabilities=relations,
                funds=list(funds or []),
                use_asset_engine=asset_engine if request is not None else None,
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
        basis: str = BASIS_MONEY_DEBT,
        fee_case_no: str = "",
        fee_offsets_claim: bool = False,
    ):
        if self.workflow is None:
            self.last_error = "请先执行核算"
            return None
        self.signoff = None
        cases = self.workflow.cases
        assets = self.task_assets() if self.task is not None else []
        relations = self.liabilities() if self.task is not None else []
        common_in = q2(D(amount))
        if common_in < ZERO:
            self.last_error = "普通到账执行款不能为负数"
            return None
        fee_val = q2(D(execution_fee))
        costs_val = q2(D(court_costs))
        if fee_val < ZERO or costs_val < ZERO:
            self.last_error = "执行费用与诉讼费不能为负数"
            return None
        conflict = self.common_fund_conflict(common_in)
        if conflict:
            self.last_error = conflict
            return None
        sources, common_gross, unknown_gross = self._fund_sources_for(common_in, cases=cases)
        asset_mode = self._needs_asset_mode(cases, assets, relations)
        totals = self.fund_totals_summary(common_in, cases=cases, assets=assets)
        confirmed_available = totals["confirmed_available"] if asset_mode else common_gross
        if confirmed_available <= ZERO:
            self.last_error = "本次实际可分配资金总额必须大于 0（普通到账款与标的物净处置款合计不能为 0，来源不明款项不计入可分配资金）"
            return None
        if q2(fee_val + costs_val) > confirmed_available:
            self.last_error = (
                f"执行费用与诉讼费合计（{q2(fee_val + costs_val)} 元）"
                f"不能超过本次已确认资金来源净额（{confirmed_available} 元）"
            )
            return None
        if asset_mode:
            # 统一资金总额口径：普通到账款 + 标的物处置款 + 来源不明款，绝不重复计入
            request_amount = totals["gross_funds"]
        else:
            request_amount = common_gross
        request = DistributionRequest(
            amount=request_amount,
            execution_fee=fee_val,
            court_costs=costs_val,
            basis=basis,
            fee_case_no=fee_case_no,
            fee_offsets_claim=fee_offsets_claim if not asset_mode else False,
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
        workflow = self._run(
            cases,
            self.cutoff,
            facts,
            request=request,
            funds=sources,
            assets=assets,
            liabilities=relations,
            use_asset_engine=asset_mode,
        )
        if workflow is None:
            return None
        self.workflow = workflow
        self.last_request = request
        self._last_common_amount = common_in
        self._last_funds = list(sources)
        self._last_asset_mode = asset_mode
        if self.task is not None:
            self.task.status = STATUS_COMPUTED
            self.task.review_open = self.pending_review_total()
            self.repo.save_task(self.task)
        return self.workflow.distribution

    # ---------- 快速计算（默认入口 · 与完整计算共用同一引擎） ----------
    def quick_debtor_options(self, cutoff: date | None = None) -> list[dict[str, Any]]:
        """自动汇总本机已有案件（按被执行人分组），供快速计算页直接读取，不要求重复录入。"""
        self.refresh()
        target_cutoff = cutoff or self.cutoff or date.today()
        try:
            lpr = self.repo.load_lpr()
        except Exception:
            lpr = LprTable([])
        grouped: dict[str, list[Case]] = {}
        for case in self.cases:
            if not case.claims:
                continue
            name = (case.debtor or "").strip() or "（未填被执行人）"
            grouped.setdefault(name, []).append(case)
        out: list[dict[str, Any]] = []
        from ..core.settlement import compute_cases

        for name, clist in grouped.items():
            try:
                balance = q2(sum((r.total_outstanding for r in compute_cases(clist, target_cutoff, lpr)), ZERO))
            except Exception:
                balance = ZERO
            has_priority = any(not cl.priority.is_none for c in clist for cl in c.claims)
            latest = max((c.updated_at or "" for c in clist), default="")
            out.append(
                {
                    "debtor": name,
                    "case_ids": [c.id for c in clist],
                    "case_count": len(clist),
                    "claim_count": sum(len(c.claims) for c in clist),
                    "balance": fmt(balance),
                    "balance_raw": balance,
                    "has_priority": has_priority,
                    "updated_at": latest,
                }
            )
        out.sort(key=lambda r: (r["updated_at"], r["debtor"]), reverse=True)
        return out

    def quick_read_cases(
        self,
        debtor: str = "",
        case_ids: list[str] | None = None,
        cutoff: date | None = None,
    ) -> dict[str, Any]:
        """自动读取已有案件、债权及估算余额，并返回是否符合快速计算边界。"""
        self.refresh()
        target_cutoff = cutoff or self.cutoff or date.today()
        target_debtor = (debtor or "").strip()
        if case_ids is not None:
            selected = set(case_ids)
            cases = [c for c in self.cases if c.id in selected]
        elif target_debtor:
            cases = [c for c in self.cases if (c.debtor or "").strip() == target_debtor and c.claims]
        elif self.task is not None and self.task.case_ids:
            cases = [c for c in self.task_cases() if c.claims]
        else:
            debtors = sorted({(c.debtor or "").strip() for c in self.cases if c.claims and (c.debtor or "").strip()})
            if len(debtors) == 1:
                target_debtor = debtors[0]
                cases = [c for c in self.cases if (c.debtor or "").strip() == target_debtor and c.claims]
            else:
                cases = [c for c in self.cases if c.claims]
        try:
            lpr = self.repo.load_lpr()
        except Exception:
            lpr = LprTable([])
        from ..core.settlement import compute_cases

        results = compute_cases(cases, target_cutoff, lpr) if cases else []
        total_outstanding = q2(sum((r.total_outstanding for r in results), ZERO))
        items = [
            {
                "case_id": r.case_id,
                "case_no": r.case_no,
                "debtor": r.debtor,
                "creditor": r.creditor,
                "principal": fmt(r.outstanding_principal),
                "outstanding": fmt(r.total_outstanding),
                "is_priority": r.is_priority,
            }
            for r in results
        ]
        # 若调用方显式指定其他被执行人或案件集，不误把旧任务的标的物/责任关系套到新被执行人上
        same_as_task = (
            self.task is not None
            and set(self.task.case_ids) == {c.id for c in cases}
            and bool(cases)
        )
        eligibility = self.quick_mode_check(
            cases=cases,
            assets=self.task_assets() if same_as_task else [],
            relations=self.liabilities() if same_as_task else [],
            fund_sources=self.task_fund_sources() if same_as_task else [],
            unknown_amount=(self.task.unknown_fund_amount if same_as_task and self.task is not None else "0"),
        )
        resolved_debtors = sorted({(c.debtor or "").strip() for c in cases if (c.debtor or "").strip()})
        resolved_debtor = target_debtor or (resolved_debtors[0] if len(resolved_debtors) == 1 else "、".join(resolved_debtors))
        return {
            "debtor": resolved_debtor,
            "cases": cases,
            "case_ids": [c.id for c in cases],
            "case_count": len(cases),
            "claim_count": len(results),
            "total_outstanding": total_outstanding,
            "items": items,
            "eligibility": eligibility,
        }

    def assess_distribution_options(
        self,
        *,
        cases: list | None = None,
        assets: list | None = None,
        relations: list | None = None,
        fund_sources: list | None = None,
        unknown_amount: Decimal | str | None = None,
        participation_status: str = "unknown",
        participation_conditions_verified: bool = False,
        enforcement_basis_verified: bool = False,
        security_interest_status: str = "unknown",
        bankruptcy_transfer_status: str = "unknown",
        measure_dates_verified: bool = False,
        same_debtor_verified: bool | None = None,
        no_participation_verified: bool = False,
        facts: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """先识别案件类型、生效法律文书与执行效力、主体类型、担保物权、破产移送状态与参与分配前提，再决定是否可确定适用分配方式。

        设计约束（只读规则判断，不改动核心金额计算引擎，不自动下法律结论）：
        - 单笔普通债权（无优先权、且未标记标的物存在担保物权）：无多债权竞争，自动确定；
        - 同一份生效法律文书下多个债权人（R-04）：拦截自动确定顺序/比例，须先核实按份或连带份额；
        - 企业法人多份生效法律文书下多个普通债权人（R-02，《执行规定》第55条、《民诉法解释》第514条）：
          必须全部核实以下法定条件：
          1) 多份不同生效法律文书，且已核实各法律文书均已生效、确定金钱给付内容并具备强制执行效力（仅录编号不够）；
          2) 多个不同债权人分别对同一企业法人被执行人申请执行；
          3) 执行标的物不存在担保物权；
          4) 破产移送状态已明确区分：「当事人不同意移送」（parties_refused）或「住所地法院不受理」（court_declined），
             排除「已受理破产」（bankruptcy_accepted）与「未知」（unknown）；
          5) 各项执行措施日期齐全且已核实准确；
          缺任一项即返回 status='undetermined'（拦截自动确定，允许生成明确标记的待核实草稿）；
        - 自然人及其他组织多笔普通债权：
          · 参与分配条件不明确（unknown）→ 拦截自动确定，允许草稿；
          · 选择「符合参与分配」（yes）须核实执行依据与生效执行效力、参与分配法定条件、同一被执行人及无担保物权；
          · 选择「未进入参与分配」（no）绝不直接推导顺序受偿，须全部核实多份不同生效法律文书及执行效力、
            多个债权人、同一被执行人、标的物无担保物权、确不适用参与分配已核实及措施日期准确无误。
        """
        case_list = list(cases) if cases is not None else self.task_cases()
        asset_list = list(assets) if assets is not None else (self.task_assets() if self.task is not None else [])
        rel_list = list(relations) if relations is not None else (self.liabilities() if self.task is not None else [])
        src_list = list(fund_sources) if fund_sources is not None else (self.task_fund_sources() if self.task is not None else [])
        unk = (
            q2(D(unknown_amount))
            if unknown_amount not in (None, "")
            else (q2(D(self.task.unknown_fund_amount or "0")) if self.task is not None else ZERO)
        )
        part = participation_status if participation_status in ("yes", "no", "unknown") else "unknown"
        sec_status = security_interest_status if security_interest_status in ("yes", "no", "unknown") else "unknown"
        valid_bk_states = (
            "parties_refused",
            "court_declined",
            "bankruptcy_accepted",
            "unknown",
            "yes_or_pending",
        )
        bk_transfer = bankruptcy_transfer_status if bankruptcy_transfer_status in valid_bk_states else "unknown"
        bk_transfer_labels = {
            "parties_refused": "当事人不同意移送破产",
            "court_declined": "住所地法院不受理破产",
            "bankruptcy_accepted": "法院已受理破产",
            "yes_or_pending": "破产移送审查中",
            "unknown": "未知／待核实",
        }
        task_facts = dict(facts) if facts is not None else (dict(self.task.facts) if self.task is not None else {})

        active_cases = [c for c in case_list if c.claims]
        claims = [cl for c in active_cases for cl in c.claims]
        debtor_types = sorted({(c.debtor_type or "").strip() for c in active_cases if (c.debtor_type or "").strip()})
        debtor_type_labels = [DEBTOR_TYPE_LABELS.get(dt, dt) for dt in debtor_types]
        has_priority = any(not cl.priority.is_none for cl in claims)
        debtors = sorted({(c.debtor or "").strip() for c in active_cases if (c.debtor or "").strip()})
        missing_measure_cases = [c.case_no for c in active_cases if c.measure_date is None]
        missing_judgment_cases = [c.case_no for c in active_cases if not (c.judgment_no or "").strip()]
        distinct_judgments = sorted({(c.judgment_no or "").strip() for c in active_cases if (c.judgment_no or "").strip()})
        distinct_creditors = sorted({(cl.creditor or "").strip() for cl in claims if (cl.creditor or "").strip()})
        same_debtor_ok = (len(active_cases) <= 1) if same_debtor_verified is None else bool(same_debtor_verified)

        base: dict[str, Any] = {
            "claim_count": len(claims),
            "case_count": len(active_cases),
            "judgment_count": len(distinct_judgments),
            "creditor_count": len(distinct_creditors),
            "debtor_types": debtor_types,
            "debtor_type_labels": debtor_type_labels,
            "has_priority": has_priority,
            "security_interest_status": sec_status,
            "bankruptcy_transfer_status": bk_transfer,
            "bankruptcy_transfer_label": bk_transfer_labels.get(bk_transfer, "未知／待核实"),
            "enforcement_basis_verified": bool(enforcement_basis_verified),
            "participation_conditions_verified": bool(participation_conditions_verified),
            "participation_status": part,
            "needs_participation_check": False,
            "needs_prereq_check": False,
            "is_same_judgment_multi_creditor": False,
            "auto_determined": False,
            "can_user_choose_mode": False,
            "allow_draft": bool(claims),
            "allowed_modes": [],
            "recommended_mode": None,
            "missing_prerequisites": [],
            "rule_ref": "",
            "summary": "",
            "verify_hint": "",
            "lock_reason": "",
            "status": "undetermined",
        }

        if not claims:
            base["allow_draft"] = False
            base["summary"] = "尚未选择带债权的案件，无法识别适用分配规则。"
            base["verify_hint"] = "请先勾选或新增案件与债权。"
            base["lock_reason"] = "缺少案件与债权信息，不能选择分配顺序。"
            return base

        if (
            bk_transfer == "bankruptcy_accepted"
            or task_facts.get("bankruptcy_accepted") == "yes"
            or task_facts.get("cross_criminal") == "yes"
        ):
            is_bk_accepted = bk_transfer == "bankruptcy_accepted" or task_facts.get("bankruptcy_accepted") == "yes"
            base["needs_prereq_check"] = True
            if is_bk_accepted:
                base["rule_ref"] = "R-10（《民诉法解释》第511条、《企业破产法》第113条）"
                base["missing_prerequisites"] = [
                    "破产移送状态为「已受理破产」：须依法中止普通民事执行分配并移交破产程序，不得按执行措施顺序或普通比例清偿"
                ]
                base["summary"] = "已拦截自动确定：被执行人已被法院裁定受理破产，普通民事执行分配顺序不再适用（仅可保留草稿参考）。"
                base["verify_hint"] = "请核对破产受理裁定书并移交破产管理人依法处理，不得出具普通民事执行正式分配方案。"
                base["lock_reason"] = "法院已受理破产，禁止自动确定或自行选择普通民事执行清偿顺序。"
            else:
                base["rule_ref"] = "R-09（《刑事裁判涉财产部分执行规定》第13条）"
                base["missing_prerequisites"] = ["已标记存在刑事涉财产执行，须暂停普通民事执行分配"]
                base["summary"] = "已标记存在刑事涉财产执行，普通民事执行分配顺序不再直接适用。"
                base["verify_hint"] = "请先人工核实刑事涉案财物处置函件，暂停自动确定分配方式（仅可保留草稿参考）。"
                base["lock_reason"] = "涉及刑民交叉，禁止自动确定或自行选择普通清偿顺序。"
            return base

        if len(debtors) != 1 or asset_list or rel_list or unk > ZERO or len(src_list) > 1:
            base["missing_prerequisites"] = ["存在多被执行人、未填被执行人、执行标的物、多笔/不明资金或复杂责任关系"]
            base["summary"] = "当前涉及多被执行人、执行标的物、多笔/不明资金或复杂责任关系，须按完整流程分别核算。"
            base["verify_hint"] = "请先核对标的物权属、担保物权、各被执行人责任关系与逐笔资金来源。"
            base["lock_reason"] = "存在复杂财产/主体情形，不能简单自动确定单一清偿顺序。"
            return base

        if len(debtor_types) != 1:
            type_desc = "、".join(debtor_type_labels) if debtor_type_labels else "未填写"
            base["missing_prerequisites"] = [f"被执行人主体类型不唯一或未明确（当前：{type_desc}）"]
            base["summary"] = f"被执行人主体类型不唯一或未明确（当前：{type_desc}），无法确定法定分配方式。"
            base["verify_hint"] = "请核对被执行人身份或营业执照，确认是自然人、其他组织还是企业法人，并避免混选不同主体案件。"
            base["lock_reason"] = "主体类型不明确或混杂，禁止自动确定或自行选择法定清偿顺序。"
            return base

        dtype = debtor_types[0]
        dtype_label = DEBTOR_TYPE_LABELS.get(dtype, dtype)

        if has_priority or sec_status == "yes":
            base["missing_prerequisites"] = ["执行标的物存在担保物权或优先受偿债权，不适用无担保普通债权直接顺序/比例分配"]
            base["rule_ref"] = "R-05（《民法典》第386条、《执行规定》第55条但书）"
            base["summary"] = (
                f"检测到执行标的物存在担保物权或优先受偿债权（被执行人：{dtype_label}），"
                "不满足《执行规定》第55条「各债权人对执行标的物均无担保物权」前提，已拦截自动确定分配方式。"
            )
            base["verify_hint"] = (
                "请先就担保标的物核对抵押/质押/留置等优先权的登记情况、法定顺位及最高受偿限额，"
                "转入「完整计算」分离担保财产后核算（当前仅可生成草稿参考）。"
            )
            base["lock_reason"] = "存在担保物权或优先受偿债权，须先分离担保财产并按法定优先顺位处理。"
            return base

        # 1) 单笔普通债权：无多债权清偿顺序冲突，系统自动确定，无需用户选择
        if len(claims) == 1:
            single_mode = MODE_SEQUENTIAL if dtype == DEBTOR_LEGAL_PERSON else MODE_PROPORTIONAL
            base.update(
                {
                    "status": "single_claim",
                    "auto_determined": True,
                    "can_user_choose_mode": False,
                    "allowed_modes": [single_mode],
                    "recommended_mode": single_mode,
                    "rule_ref": "单一普通债权（无多债权顺位竞争）",
                    "summary": f"已自动识别：被执行人为{dtype_label}，仅 1 笔普通债权（无优先权），无需选择多债权分配顺序，系统自动核算。",
                    "verify_hint": "",
                    "lock_reason": "单一普通债权不涉及多债权清偿顺序切换。",
                }
            )
            return base

        # 2) 反例拦截：同一份生效法律文书下多个债权人（R-04）不适用《执行规定》第55条多份文书清偿顺序
        same_judgment = (
            (len(active_cases) == 1 and len(claims) >= 2)
            or (not missing_judgment_cases and len(distinct_judgments) == 1 and len(claims) >= 2)
        )
        if same_judgment:
            jno = distinct_judgments[0] if distinct_judgments else active_cases[0].case_no
            base.update(
                {
                    "status": "undetermined",
                    "is_same_judgment_multi_creditor": True,
                    "needs_prereq_check": True,
                    "auto_determined": False,
                    "can_user_choose_mode": False,
                    "allow_draft": True,
                    "allowed_modes": [],
                    "recommended_mode": None,
                    "missing_prerequisites": [
                        f"同一生效法律文书（{jno}）下存在 {len(claims)} 笔债权，不适用《执行规定》第55条多份生效法律文书按措施顺序受偿",
                        "须核实各债权人在该生效文书下属于按份债权还是连带债权及各自份额比例（《民法典》第517、518条）",
                    ],
                    "rule_ref": "R-04（《民法典》第517、518条）",
                    "summary": (
                        f"已拦截自动确定：检测到同一生效法律文书（{jno}）下存在多个债权人，"
                        "不适用多份文书按执行措施顺序清偿，请先核实按份/连带份额关系（可先生成草稿参考）。"
                    ),
                    "verify_hint": "请查阅原判决/调解书主文，确认各债权人属于按份债权还是连带债权及各自份额，不得直接按查封先后或默认比例定案。",
                    "lock_reason": "同一生效法律文书下多个债权人须按 R-04 核实份额关系，禁止自动确定顺序受偿。",
                }
            )
            return base

        if len(distinct_creditors) < 2:
            base.update(
                {
                    "status": "undetermined",
                    "needs_prereq_check": True,
                    "auto_determined": False,
                    "allow_draft": True,
                    "missing_prerequisites": ["当前多笔债权指向同一申请执行人（非多个债权人），不适用多债权人竞争规则，请核对债权人名称与是否重复录入"],
                    "rule_ref": "待核实债权人主体",
                    "summary": "检测到多笔债权属于同一申请执行人，暂不自动确定多债权人分配方式，请核对是否重复录入。",
                    "verify_hint": "请核对各案申请执行人全称及是否属于不同债权。",
                    "lock_reason": "非多个债权人竞争情形，须人工核实后再确定分配方式。",
                }
            )
            return base

        # 3) 企业法人多份生效法律文书下多个普通债权人（R-02）：生效与执行效力 + 五项法定条件缺一不可
        if dtype == DEBTOR_LEGAL_PERSON:
            base["needs_prereq_check"] = True
            missing: list[str] = []
            if missing_judgment_cases or len(distinct_judgments) < 2:
                if missing_judgment_cases:
                    missing.append(
                        f"未核实属于多份不同生效法律文书：请补填执行依据文号（缺失：{', '.join(missing_judgment_cases[:3])}）"
                    )
                else:
                    missing.append("未满足多份不同生效法律文书前提，请核对各案执行依据文号")
            if not enforcement_basis_verified:
                missing.append(
                    "仅核对执行依据编号不够：尚未核实各案法律文书均已生效、确定金钱给付内容且具备强制执行效力"
                )
            if not same_debtor_ok:
                missing.append("未核实多个案件确属同一企业法人被执行人（须核对统一社会信用代码，同名不等于同一主体）")
            if sec_status != "no":
                missing.append("未核实执行标的物是否存在担保物权（《执行规定》第55条要求各债权人对标的物均无担保物权）")
            if task_facts.get("bankruptcy_accepted") != "no" and (
                "bankruptcy_accepted" in task_facts or bk_transfer not in ("parties_refused", "court_declined")
            ):
                missing.append("未核实被执行人是否已被法院裁定受理破产")
            if bk_transfer == "yes_or_pending":
                missing.append("破产移送状态为审查中／涉及移送破产：应优先审查执转破，不得直接按执行措施顺序受偿")
            elif bk_transfer not in ("parties_refused", "court_declined"):
                missing.append(
                    "破产移送状态未知：须明确核实属于「当事人不同意移送破产」「住所地法院不受理破产」还是「已受理破产」（《民诉法解释》第514条）"
                )
            if missing_measure_cases:
                missing.append(f"缺少执行措施日期：请补填 {', '.join(missing_measure_cases[:3])} 的查封/扣押/冻结日期")
            elif not measure_dates_verified:
                missing.append("未核实各项查封、扣押、冻结措施的具体采取日期及先后顺序是否准确")

            if missing:
                base.update(
                    {
                        "status": "undetermined",
                        "auto_determined": False,
                        "can_user_choose_mode": False,
                        "allow_draft": True,
                        "allowed_modes": [],
                        "recommended_mode": None,
                        "missing_prerequisites": missing,
                        "rule_ref": "R-02（《执行规定》第55条、《民诉法解释》第514条 · 条件待核实）",
                        "summary": (
                            f"已拦截自动确定：被执行人为企业法人（{len(claims)} 笔普通债权），"
                            f"适用 R-02 顺序受偿尚有 {len(missing)} 项法定条件未核实，不能自动锁定分配方式（可先生成待核实草稿）。"
                        ),
                        "verify_hint": "须逐项核实：" + "；".join(missing) + "。",
                        "lock_reason": "企业法人顺序清偿（R-02）前置法定条件未全部核实，禁止自动确定或自行选择清偿顺序。",
                    }
                )
                return base

            bk_desc = bk_transfer_labels[bk_transfer]
            base.update(
                {
                    "status": "guided_sequential",
                    "auto_determined": True,
                    "can_user_choose_mode": False,
                    "allow_draft": True,
                    "allowed_modes": [MODE_SEQUENTIAL],
                    "recommended_mode": MODE_SEQUENTIAL,
                    "missing_prerequisites": [],
                    "rule_ref": f"R-02（《民诉法解释》第514条〔{bk_desc}〕、《执行规定》第55条）",
                    "summary": (
                        f"已核实全部前置条件：同一企业法人、{len(distinct_judgments)} 份已生效且具执行力法律文书、{len(distinct_creditors)} 个普通债权人、"
                        f"执行标的物无担保物权、破产移送状态为「{bk_desc}」（未受理破产）且执行措施日期已核实，参考 R-02 按执行措施先后顺序试算。"
                    ),
                    "verify_hint": "正式导出前仍须在复核页完成资金核实、法律事实与规则逐项签署确认。",
                    "lock_reason": "企业法人在满足 R-02 全部前提时适用执行措施先后顺序，不适用参与分配比例。",
                }
            )
            return base

        # 4) 自然人 / 其他组织多份生效法律文书下多个普通债权人
        base["needs_participation_check"] = True
        base["needs_prereq_check"] = True

        if part == "unknown":
            missing = [
                "尚未核实是否符合并已依法启动参与分配程序（被执行人财产不足清偿全部债务且其他债权人已申请参与分配）",
            ]
            if missing_judgment_cases:
                missing.append(f"缺少执行依据文号：请补填 {', '.join(missing_judgment_cases[:3])} 的执行依据编号")
            if not enforcement_basis_verified:
                missing.append("尚未核实各案执行依据均已生效、确定金钱给付内容且具备强制执行效力")
            if sec_status != "no":
                missing.append("未核实执行标的物是否存在担保物权/优先受偿权")
            base.update(
                {
                    "status": "undetermined",
                    "auto_determined": False,
                    "can_user_choose_mode": False,
                    "allow_draft": True,
                    "allowed_modes": [],
                    "recommended_mode": None,
                    "missing_prerequisites": missing,
                    "rule_ref": "R-01 / 参与分配条件与执行依据待核实",
                    "summary": (
                        f"已拦截自动确定：被执行人为{dtype_label}（{len(claims)} 笔普通债权），"
                        "参与分配条件与执行依据尚未核实，系统不自动下法律结论（可先生成待核实草稿）。"
                    ),
                    "verify_hint": "请先核实：" + "；".join(missing) + "。",
                    "lock_reason": "参与分配适用条件及执行依据不明确，禁止自动确定或自行选择法定清偿顺序。",
                }
            )
            return base

        if part == "yes":
            missing = []
            if missing_judgment_cases:
                missing.append(
                    f"缺少执行依据文号（《民诉法解释》第506条要求普通债权人已取得执行依据）：请补填 {', '.join(missing_judgment_cases[:3])}"
                )
            if not enforcement_basis_verified:
                missing.append("仅录有编号不够：尚未核实各参与分配普通债权人的法律文书均已生效且具备强制执行效力")
            if not participation_conditions_verified:
                missing.append(
                    "尚未逐项核实参与分配法定条件（被执行人财产不能清偿所有债权、在执行开始后至财产执行终结前提出申请）"
                )
            if not same_debtor_ok:
                missing.append("未核实多个案件确属同一自然人/其他组织被执行人（须核对身份证号或统一社会信用代码）")
            if sec_status != "no":
                missing.append("未核实执行标的物是否存在担保物权/优先受偿权（存在担保物权须先就担保财产优先清偿）")
            if missing:
                base.update(
                    {
                        "status": "undetermined",
                        "auto_determined": False,
                        "can_user_choose_mode": False,
                        "allow_draft": True,
                        "allowed_modes": [],
                        "recommended_mode": None,
                        "missing_prerequisites": missing,
                        "rule_ref": "R-01（参与分配条件与执行依据待核实）",
                        "summary": (
                            f"已拦截自动确定：虽已标记符合参与分配，但尚有 {len(missing)} 项参与分配条件或执行依据核实未完成（可先生成待核实草稿）。"
                        ),
                        "verify_hint": "请先核实：" + "；".join(missing) + "。",
                        "lock_reason": "参与分配条件或执行依据核实未完成，暂不自动确定正式分配方式。",
                    }
                )
                return base
            base.update(
                {
                    "status": "guided_proportional",
                    "auto_determined": True,
                    "can_user_choose_mode": False,
                    "allow_draft": True,
                    "allowed_modes": [MODE_PROPORTIONAL],
                    "recommended_mode": MODE_PROPORTIONAL,
                    "missing_prerequisites": [],
                    "rule_ref": "R-01（《民诉法解释》第506–508条）",
                    "summary": (
                        f"已核实前置条件：同一{dtype_label}被执行人、各普通债权人均持已生效且具执行力依据、无担保物权且符合参与分配条件，参考 R-01 按债权比例试算。"
                    ),
                    "verify_hint": "正式定案前仍须核实参与分配申请时间、执行依据及资金来源，由执行法院审查准许。",
                    "lock_reason": "已按 R-01 参与分配条件确定比例试算；如不符合参与分配请先更正前置条件。",
                }
            )
            return base

        # part == "no"（用户选择「未进入参与分配」）：绝不能仅凭此勾选就自动推导顺序受偿！
        # 适用《执行规定》第55条顺序受偿须全部核实多份不同生效法律文书及执行效力、多个债权人、同一被执行人、
        # 标的物无担保物权、确不适用参与分配及各项执行措施日期准确。
        missing = []
        if missing_judgment_cases or len(distinct_judgments) < 2:
            if missing_judgment_cases:
                missing.append(
                    f"未核实属于多份不同生效法律文书：请补填执行依据文号（缺失：{', '.join(missing_judgment_cases[:3])}）"
                )
            else:
                missing.append("未满足多份不同生效法律文书前提，请核对各案执行依据文号")
        if not enforcement_basis_verified:
            missing.append("仅核对执行依据编号不够：尚未核实各案法律文书均已生效、确定金钱给付内容且具备强制执行效力")
        if not same_debtor_ok:
            missing.append("未核实多个案件确属同一自然人/其他组织被执行人")
        if sec_status != "no":
            missing.append("未核实执行标的物是否存在担保物权（《执行规定》第55条要求均无担保物权）")
        if not no_participation_verified:
            missing.append(
                "不能仅凭选择「未进入参与分配」就自动认定顺序受偿：须人工核实确不适用参与分配"
                "（如被执行人财产足以清偿，或执行终结前确无其他债权人提出合格参与分配申请）"
            )
        if missing_measure_cases:
            missing.append(f"缺少执行措施日期：请补填 {', '.join(missing_measure_cases[:3])} 的查封/扣押/冻结日期")
        elif not measure_dates_verified:
            missing.append("未核实各项查封、扣押、冻结措施的具体采取日期及先后顺序是否准确")

        if missing:
            base.update(
                {
                    "status": "undetermined",
                    "auto_determined": False,
                    "can_user_choose_mode": False,
                    "allow_draft": True,
                    "allowed_modes": [],
                    "recommended_mode": None,
                    "missing_prerequisites": missing,
                    "rule_ref": "《执行规定》第55条 / 未进入参与分配前提与执行依据待核实",
                    "summary": (
                        f"已拦截自动确定：自然人/其他组织不能仅凭「未进入参与分配」就自动认定按执行措施顺序受偿，"
                        f"尚有 {len(missing)} 项法定条件未核实（可先生成待核实草稿）。"
                    ),
                    "verify_hint": "请逐项核实：" + "；".join(missing) + "。",
                    "lock_reason": "未进入参与分配情形下适用《执行规定》第55条的前置条件与执行依据尚未全部核实，禁止自动锁定顺序受偿。",
                }
            )
            return base

        base.update(
            {
                "status": "guided_sequential",
                "auto_determined": True,
                "can_user_choose_mode": False,
                "allow_draft": True,
                "allowed_modes": [MODE_SEQUENTIAL],
                "recommended_mode": MODE_SEQUENTIAL,
                "missing_prerequisites": [],
                "rule_ref": "《执行规定》第55条（已核实执行依据效力、确不适用参与分配且全部前置条件齐备）",
                "summary": (
                    f"已核实全部前置条件：同一{dtype_label}、{len(distinct_judgments)} 份已生效且具执行力法律文书、{len(distinct_creditors)} 个普通债权人、"
                    "标的物无担保物权、确不适用参与分配且执行措施日期已核实，按执行措施先后顺序试算。"
                ),
                "verify_hint": "正式导出前仍须在复核页完成资金核实、法律事实与规则确认。",
                "lock_reason": "已核实执行依据效力、确不适用参与分配及《执行规定》第55条全部前提，按执行措施先后顺序试算。",
            }
        )
        return base

    def quick_mode_check(
        self,
        *,
        cases: list | None = None,
        assets: list | None = None,
        relations: list | None = None,
        fund_sources: list | None = None,
        unknown_amount: Decimal | str | None = None,
    ) -> dict[str, Any]:
        """判断当前案件与资金是否符合「快速计算」边界；复杂情形一律返回四要素结构化风险说明并提示转入完整计算。"""
        case_list = list(cases) if cases is not None else self.task_cases()
        asset_list = list(assets) if assets is not None else (self.task_assets() if self.task is not None else [])
        rel_list = list(relations) if relations is not None else (self.liabilities() if self.task is not None else [])
        src_list = list(fund_sources) if fund_sources is not None else (self.task_fund_sources() if self.task is not None else [])
        unk = (
            q2(D(unknown_amount))
            if unknown_amount not in (None, "")
            else (q2(D(self.task.unknown_fund_amount or "0")) if self.task is not None else ZERO)
        )
        reasons: list[str] = []
        issues: list[dict[str, str]] = []
        debtors: list[str] = []
        for c in case_list:
            d = (c.debtor or "").strip()
            if d and d not in debtors:
                debtors.append(d)
        for a in asset_list:
            d = (a.debtor or "").strip()
            if d and d not in debtors:
                debtors.append(d)
        for s in src_list:
            if s.source_type != FUND_SOURCE_UNKNOWN:
                d = (s.debtor or "").strip()
                if d and d not in debtors:
                    debtors.append(d)

        def _add_issue(code: str, reason: str, problem: str, why: str, verify: str, next_step: str) -> None:
            reasons.append(reason)
            issues.append(
                {
                    "code": code,
                    "problem": problem,
                    "why": why,
                    "verify": verify,
                    "next_step": next_step,
                }
            )

        if not case_list or not any(c.claims for c in case_list):
            _add_issue(
                "NO_CLAIMS",
                "尚未找到可核算的案件与债权，请先添加案件或转入「完整计算」。",
                "当前还没有带债权的执行案件。",
                "缺少本金、计息起算日等基础债权信息，无法计算剩余债权与分配额。",
                "请核对生效法律文书中的案号、债权人、本金与利息约定。",
                "点击「新增 / 管理案件」录入案件与债权，或点击「勾选案件 / 看详情」选择已有案件。",
            )
        elif len(debtors) == 0:
            _add_issue(
                "MISSING_DEBTOR",
                "案件未填写被执行人，资金归属不明，请补充被执行人或转入「完整计算」。",
                "所选案件未填写被执行人姓名或单位全称。",
                "无法确认到账款项归属主体，也无法判断应适用的主体分配规则。",
                "请核对执行依据中的被执行人全称及主体类型（自然人/其他组织/企业法人）。",
                "点击「新增 / 管理案件」补全被执行人信息后再计算。",
            )
        elif len(debtors) > 1:
            joined = "、".join(debtors)
            _add_issue(
                "MULTI_DEBTOR",
                f"涉及多个被执行人（{joined}），须明确责任关系与各自资金归属，请转入「完整计算」。",
                f"同时涉及多个被执行人（{joined}）。",
                "不同被执行人的财产不能仅因进入同一任务就混合分配，否则会导致错误串用资金。",
                "请核实各被执行人是单独责任、连带责任、按份责任还是担保责任，以及每笔资金分别归属谁。",
                "点击「转入完整计算」→ 第 3 步打开「责任关系（多被执行人）」与「资金来源明细」逐项登记并核实。",
            )

        debtor_types = sorted({(c.debtor_type or "").strip() for c in case_list if c.claims and (c.debtor_type or "").strip()})
        if len(debtor_types) > 1:
            t_labels = "、".join(DEBTOR_TYPE_LABELS.get(t, t) for t in debtor_types)
            _add_issue(
                "MIXED_DEBTOR_TYPES",
                f"所选案件包含不同主体类型（{t_labels}），适用分配规则不同，请核实后转入「完整计算」。",
                f"所选案件混杂了不同被执行人主体类型（{t_labels}）。",
                "自然人/其他组织与企业法人适用的参与分配及清偿顺序规则不同，不能套用同一种简单计算方式。",
                "请核对各案被执行人的真实身份或营业执照，确认是否错把不同主体的案件选在一起。",
                "点击「勾选案件 / 看详情」核对拆分，或点击「转入完整计算」分别核实处理。",
            )

        if asset_list:
            _add_issue(
                "HAS_ASSETS",
                f"已录入 {len(asset_list)} 项执行标的物，涉及标的物处置款与剩余款项处理，请转入「完整计算」。",
                f"已录入 {len(asset_list)} 项房产/车辆/股权等执行标的物。",
                "标的物处置款须单独扣除处置费用并优先清偿对应优先权，且剩余款项是否并入普通池需人工确认。",
                "请核对每项标的物的权属、实际到账金额、处置费用以及剩余款项处理意见。",
                "点击「转入完整计算」→ 第 3 步在「执行标的物与资金来源」中逐项核对确认。",
            )

        if len(src_list) > 1 or any(s.source_type != FUND_SOURCE_COMMON for s in src_list) or unk > ZERO:
            _add_issue(
                "COMPLEX_FUNDS",
                "存在多笔资金来源、标的物资金或来源不明款项，请转入「完整计算」逐笔登记并核实。",
                "存在多笔不同资金来源、标的物处置款或来源/归属尚未明确的款项。",
                "来源不明的款项依法不得参与任何分配；多笔不同归属的款项直接合并易造成重复计入或串户分配。",
                "请核对银行回单或案款专户流水，逐笔确认金额、来源、对应被执行人及核实状态。",
                "点击「转入完整计算」→ 第 3 步打开「资金来源明细」逐笔登记并完成核实。",
            )

        prio_claims = [cl for c in case_list for cl in c.claims if not cl.priority.is_none]
        if prio_claims:
            prio_names = "、".join(sorted({PRIORITY_LABELS.get(cl.priority.type, cl.priority.type) for cl in prio_claims}))
            _add_issue(
                "HAS_PRIORITY",
                f"存在优先权债权（{prio_names}），须关联标的物并核对顺位与限额，请转入「完整计算」。",
                f"检测到 {len(prio_claims)} 笔优先受偿债权（{prio_names}）。",
                "优先债权依法仅就对应标的物按法定顺位与限额优先受偿，不能并入普通债权直接分摊。",
                "请核对优先权对应的具体执行标的物、是否已办理登记、法定顺位及最高受偿限额。",
                "点击「转入完整计算」→ 第 3 步录入对应标的物，并在第 2 步债权页关联标的物并核对确认。",
            )

        if rel_list:
            _add_issue(
                "HAS_LIABILITIES",
                "已录入多主体责任关系，请转入「完整计算」核对确认。",
                f"已录入 {len(rel_list)} 条多被执行人责任关系记录。",
                "涉及连带、按份或担保责任时须按责任范围限制受偿对象与金额，不能按单一普通债务直接分配。",
                "请核对各责任关系的执行依据、责任份额及人工核对状态。",
                "点击「转入完整计算」→ 第 3 步打开「责任关系（多被执行人）」逐条核对后再核算。",
            )

        return {
            "eligible": not reasons,
            "reasons": reasons,
            "issues": issues,
            "recommend_full": bool(reasons),
            "debtors": debtors,
        }

    def quick_calculate(
        self,
        amount: Decimal | str,
        execution_fee: Decimal | str = "0",
        *,
        other_fees: Decimal | str = "0",
        mode: str = MODE_PROPORTIONAL,
        basis: str = BASIS_MONEY_DEBT,
        cutoff: date | None = None,
        debtor: str = "",
        case_ids: list[str] | None = None,
        task_name: str = "",
    ) -> dict[str, Any]:
        """快速计算入口：单页输入到位金额与费用，与完整计算共用同一引擎与复核/闭合规则。

        边界约束：
        - 遇多被执行人、多笔资金来源、标的物、优先权或责任关系时，提示转入完整计算；
        - 不跳过资金核实、法律事实确认、规则确认与金额闭合检查；
        - 计算结果默认标记为草稿（formal_ready == False），完成复核后方可正式导出。
        """
        target_cutoff = cutoff or self.cutoff or date.today()
        loaded = self.quick_read_cases(debtor=debtor, case_ids=case_ids, cutoff=target_cutoff)
        cases = loaded["cases"]
        resolved_ids = loaded["case_ids"]
        resolved_debtor = loaded["debtor"]
        eligibility = loaded["eligibility"]

        same_as_current = (
            self.task is not None
            and set(self.task.case_ids) == set(resolved_ids)
            and bool(resolved_ids)
        )
        if not eligibility["eligible"]:
            if not same_as_current and resolved_ids:
                title = (task_name or "").strip() or f"核算-{resolved_debtor or '未命名'}-{target_cutoff.isoformat()}"
                self.new_task(
                    name=title,
                    debtor=resolved_debtor,
                    cutoff=target_cutoff,
                    amount=str(amount or "0"),
                    entry_mode="full",
                )
                self.attach_cases(resolved_ids)
            if self.task is not None:
                self.save_task(
                    amount=str(amount or "0"),
                    execution_fee=str(execution_fee or "0"),
                    other_fees=str(other_fees or "0"),
                    mode=mode,
                    basis=basis,
                    cutoff=target_cutoff.isoformat(),
                )
            self.last_error = "；".join(eligibility["reasons"])
            return {
                "ok": False,
                "escalate_to_full": True,
                "reasons": list(eligibility["reasons"]),
                "issues": list(eligibility.get("issues", [])),
                "workflow": None,
                "distribution": None,
                "draft": True,
                "closure_ok": False,
                "consistency_errors": [],
            }

        # 复用或准备快速计算任务，确保改金额重算不堆积重复草稿
        reuse = same_as_current and self.task.entry_mode == "quick"
        if not reuse and resolved_ids:
            title = (task_name or "").strip() or f"快速核算-{resolved_debtor or '未命名'}-{target_cutoff.isoformat()}"
            self.new_task(
                name=title,
                debtor=resolved_debtor,
                cutoff=target_cutoff,
                amount=str(amount or "0"),
                entry_mode="quick",
            )
            self.attach_cases(resolved_ids)

        self.save_task(
            debtor=resolved_debtor,
            amount=str(amount or "0"),
            execution_fee=str(execution_fee or "0"),
            other_fees=str(other_fees or "0"),
            mode=mode,
            basis=basis,
            priority_first=True,
            cutoff=target_cutoff.isoformat(),
            entry_mode="quick",
            step=4,
        )
        wf = self.compute(target_cutoff, case_ids=resolved_ids)
        if wf is None:
            return {
                "ok": False,
                "escalate_to_full": False,
                "reasons": [self.last_error or "债权核算失败"],
                "workflow": None,
                "distribution": None,
                "draft": True,
                "closure_ok": False,
                "consistency_errors": [],
            }
        dist = self.distribute(
            amount,
            execution_fee,
            mode=mode,
            priority_first=True,
            court_costs=other_fees,
            basis=basis,
        )
        if dist is None:
            return {
                "ok": False,
                "escalate_to_full": False,
                "reasons": [self.last_error or "分配计算失败"],
                "workflow": self.workflow,
                "distribution": None,
                "draft": True,
                "closure_ok": False,
                "consistency_errors": [],
            }
        from ..export.snapshot import validate_consistency

        consistency_errors = validate_consistency(self.workflow.snapshot)
        closure_ok = (dist.allocated_total + dist.unallocated == dist.distributable) and not consistency_errors
        return {
            "ok": True,
            "escalate_to_full": False,
            "reasons": [],
            "workflow": self.workflow,
            "distribution": dist,
            "draft": not self.formal_ready(),
            "closure_ok": closure_ok,
            "consistency_errors": consistency_errors,
        }

    def switch_to_full_mode(self) -> MobileTask | None:
        """将当前快速计算任务平滑转入完整计算（保留全部已选案件、金额与费用）。"""
        if self.task is None:
            return None
        self.save_task(entry_mode="full", step=3 if self.task.case_ids else 2)
        return self.task

    # ---------- 关键法律事实 ----------
    def set_key_fact(self, field: str, value: str):
        """切换三态事实后立即重算复核结果（金额不变，只影响规则判断与阻断）。"""
        if self.task is None:
            self.last_error = "请先新建核算"
            return None
        self.task.set_fact(field, value)
        self._invalidate_review()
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

    def signoff_valid(self) -> bool:
        """当前工作流的快照是否已记录与当前签署一致的人工复核人、时间与说明。"""
        if not self.signoff or not self.signoff.get("actor") or not self.signoff.get("at"):
            return False
        if self.workflow is None:
            return False
        recorded = (self.workflow.snapshot.get("meta") or {}).get("review_signoff") or {}
        return recorded.get("actor") == self.signoff.get("actor") and recorded.get("at") == self.signoff.get("at")

    def formal_ready(self) -> bool:
        """正式导出条件：无错误、无阻断项，且已完成人工复核签署（人、时间、说明）。"""
        return bool(self.workflow and self.workflow.review.formal_ready and self.signoff_valid())

    def review_blockers(self) -> list[str]:
        if not self.workflow:
            return []
        return sorted({i.code for i in self.workflow.review.blockers})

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
            if item.code == "ALL_PASS":
                key = "passed"
            elif item.level in (LEVEL_BLOCKER, "error"):
                key = "must"
            elif item.code.startswith("RULE_") or item.code == "KEY_FACT_UNKNOWN":
                key = "facts"
            elif item.level == "warning":
                key = "money" if item.code in MONEY_REVIEW_CODES else "warn"
            elif item.level == "info":
                key = "warn"
            else:
                key = "warn"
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
        """复核通过：记录确认人、时间、说明，并把签署信息写入不可变快照。

        必须同时满足：无计算错误、无阻断项（关键事实/适用规则/优先权/标的物/责任关系均已确认）。
        记录复核人、时间、说明后重新生成快照并落库；之后任何数据修改都会使该签署失效。
        """
        if self.workflow is None:
            raise RuntimeError("请先执行核算与分配")
        if not self.workflow.review.passed:
            raise RuntimeError("存在计算错误，不能复核通过")
        if not self.workflow.review.formal_ready:
            codes = "、".join(self.review_blockers()[:6])
            raise RuntimeError(f"存在未处理的阻断事项（{codes or '待核实事项'}），只能生成草稿／待复核材料")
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
            self.signoff = None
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
            is_ref = getattr(ev.rule, "authority", "statutory") == "internal_reference"
            basis_text = (
                "【内部办案参考·非法律依据】" + "；".join(f"{b.source}{b.article}" for b in getattr(ev.rule, "reference_basis", []))
                if is_ref
                else "；".join(f"{b.source}{b.article}" for b in ev.rule.legal_basis)
            )
            rows.append(
                {
                    "id": ev.rule.id,
                    "title": ev.rule.title,
                    "authority": getattr(ev.rule, "authority", "statutory"),
                    "status": ev.status_label,
                    "status_code": ev.status,
                    "pending": len(ev.pending_confirmations),
                    "confirmations": list(ev.rule.manual_confirm),
                    "confirmed": list(current_conf.get(ev.rule.id, [])),
                    "basis": basis_text,
                    "summary": ev.rule.summary,
                    "notes": ev.rule.notes,
                }
            )
        return rows

    def confirm(self, rule_id: str, item: str, confirmed: bool, actor: str = "", note: str = "") -> None:
        """逐项确认/取消规则的必要事项（记录确认人、时间、事项、说明），并即时重算复核结论。"""
        who = (actor or "").strip() or self.repo.get_setting("operator", "")
        if confirmed and not who:
            raise ValueError("确认规则事项前请填写确认人（可在复核页或「设置」中填写）")
        self.repo.set_confirmation(rule_id, item, confirmed, scope=self._confirm_scope, actor=who, note=note)
        if self.workflow is None:
            return
        self._invalidate_review()
        from ..rules.engine import build_facts

        facts_extra = {"lpr_verified": self.repo.get_setting("lpr_verified") == "1"}
        if self.task is not None:
            facts_extra.update(self.task.facts_bool())
        elif self._facts:
            facts_extra.update({k: v for k, v in self._facts.items() if k != "lpr_verified"})
        workflow = self._run(self.workflow.cases, self.cutoff, facts_extra, request=self.last_request)
        if workflow is not None:
            self.workflow = workflow
        if self.task is not None:
            self.task.review_open = self.pending_review_total()
            self.repo.save_task(self.task)

    def rule_tasks(self) -> list[dict[str, Any]]:
        """适用规则的必要确认事项与无法判断的规则（供「人工复核 → 适用规则」逐项确认）。"""
        if not self.workflow:
            return []
        conf = self.repo.get_confirmations(scope=self._confirm_scope)
        out: list[dict[str, Any]] = []
        for ev in self.workflow.evaluations:
            is_ref = getattr(ev.rule, "authority", "statutory") == "internal_reference"
            basis_text = (
                "【内部办案参考·非法律依据】" + "；".join(f"{b.source}{b.article}" for b in getattr(ev.rule, "reference_basis", []))
                if is_ref
                else "；".join(f"{b.source}{b.article}" for b in ev.rule.legal_basis)
            )
            if ev.status == "undetermined":
                out.append(
                    {
                        "rule_id": ev.rule.id,
                        "title": ev.rule.title,
                        "authority": getattr(ev.rule, "authority", "statutory"),
                        "basis": basis_text,
                        "status": "undetermined",
                        "status_label": "事实不足，无法判断（阻断正式导出）",
                        "items": [],
                        "pending": 0,
                        "note": ev.rule.notes or ev.rule.summary,
                    }
                )
                continue
            if ev.status != "applicable":
                continue
            confirmed = set(conf.get(ev.rule.id, []))
            items = [{"item": it, "confirmed": it in confirmed} for it in ev.rule.manual_confirm]
            pending = sum(1 for it in items if not it["confirmed"])
            if pending == 0:
                continue
            out.append(
                {
                    "rule_id": ev.rule.id,
                    "title": ev.rule.title,
                    "authority": getattr(ev.rule, "authority", "statutory"),
                    "basis": basis_text,
                    "status": "applicable",
                    "status_label": f"适用，尚有 {pending} 项待确认",
                    "items": items,
                    "pending": pending,
                    "note": ev.rule.notes or ev.rule.summary,
                }
            )
        return out

    def confirmation_records(self) -> list[dict[str, Any]]:
        """当前作用域内规则事项确认留痕（确认人、时间、事项、说明）。"""
        return self.repo.list_confirmation_records(scope=self._confirm_scope)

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

        正式导出必须同时满足（缺一不可）：
        1. 无计算错误；
        2. 无未处理的关键事实、未确认的法律规则；
        3. 所有必须核对的优先权、标的物、责任关系与款项来源均已确认；
        4. 已记录人工复核人、复核时间与复核说明（签署与当前快照一致）。
        仅存在阻断项（无计算错误）时允许 draft=True 导出草稿：文件名、正文、首页、
        页眉/页脚均带「草稿／待复核」标记。存在计算错误时任何导出都不允许。
        """
        if self.workflow is None:
            raise RuntimeError("请先执行核算")
        review = self.workflow.review
        if not review.passed:
            raise RuntimeError("复核存在计算错误，禁止导出任何文书")
        formal_ok = review.formal_ready and self.signoff_valid()
        if not formal_ok and not draft:
            if not review.formal_ready:
                raise RuntimeError("存在未处理的阻断事项，只能生成草稿／待复核材料")
            raise RuntimeError("尚未记录人工复核人、时间与说明，只能生成草稿／待复核材料")
        if not debtor:
            debtors = [c.debtor.strip() for c in self.workflow.cases if (c.debtor or "").strip()]
            debtor = debtors[0] if debtors else ""
        snapshot = self.workflow.snapshot
        is_draft = bool(draft and not formal_ok)
        prefix = ""
        if is_draft:
            snapshot = copy.deepcopy(snapshot)
            snapshot["draft"] = True
            snapshot["meta"] = {
                **(snapshot.get("meta") or {}),
                "draft": True,
                "draft_reason": "存在未处理阻断事项或尚未完成人工复核签署，仅供内部复核，不得作为正式分配方案",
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
        if not review.passed:
            state = "存在错误"
        elif not review.formal_ready:
            state = "待处理阻断项"
        elif not self.signoff_valid():
            state = "待人工复核签署"
        else:
            state = "可出正式"
        extra: dict[str, str] = {}
        if dist is not None and getattr(dist, "asset_mode", False):
            extra["优先受偿"] = fmt(sum((a.priority_paid_total for a in dist.asset_results), D("0")))
            extra["暂不分配"] = fmt(dist.held_remainder + dist.unattributed_total + dist.unknown_source_amount)
        return {
            "债权条数": str(len(self.workflow.results)),
            "未清偿合计": fmt(self.workflow.snapshot.get("total_outstanding", "0")),
            "可分配": fmt(dist.distributable) if dist else "—",
            "已分配": fmt(dist.allocated_total) if dist else "—",
            "复核": state,
            "阻断项": str(len(review.blockers)),
            "快照": self.workflow.snapshot.get("snapshot_id", ""),
            **extra,
        }

    # ---------- 批量导入（事务） ----------
    def import_rows_atomic(self, rows: list) -> tuple[int, int]:
        """批量导入：任何一行写入失败都整体回滚，绝不留下半套数据；重复案件/债权自动跳过。"""
        from .importer import apply_rows, mark_duplicates

        backup = {key: value for key, value in self.repo.store.list(NS_CASE)}
        mark_duplicates(rows, self.repo.list_cases())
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
            keys = {(row.case_no.strip(), row.debtor.strip()) for row in rows if row.ok and not row.duplicate}
            matched = [
                c.id for c in self.cases if ((c.case_no or "").strip(), (c.debtor or "").strip()) in keys
            ]
            if matched:
                self._invalidate_review()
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
        source_path = Path(src)
        store.close()
        try:
            EncryptedStore.restore_backup(db_path, source_path, backup_passphrase)
        finally:
            store.passphrase = current_pass
            store.open()
            # 导入成功、失败后都清理 SAF 临时副本（仅清理本应用生成的临时文件）
            if source_path.name.startswith("execfund-import-"):
                try:
                    source_path.unlink(missing_ok=True)
                except OSError:
                    pass
        self.refresh()
        self.workflow = None
        self.task = None
        self.last_request = None
        self._last_funds = []
        self._last_common_amount = None
        self.signoff = None
        self.repo.log("从备份恢复存储", Path(src).name)

    # ---------- 设置 ----------
    def settings(self) -> dict[str, str]:
        return self.repo.all_settings()

    def set_setting(self, key: str, value: str) -> None:
        self.repo.set_setting(key, value)

    def audit(self, limit: int = 200) -> list[dict]:
        return self.repo.list_audit(limit)
