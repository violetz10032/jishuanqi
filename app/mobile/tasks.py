"""手机端「一次核算任务」的数据模型。

手机端把一次完整的执行款核算压缩成一条任务记录：
新建核算 → 添加案件 → 输入执行款 → 自动核算 → 人工复核 → 导出材料。
任务记录会被自动保存，应用被杀掉后重新进入可以接着做。

设计约束：
1. 金额一律按字符串保存（界面原样输入），需要计算时再转 Decimal，避免二进制浮点误差；
2. 关键法律事实使用 UNKNOWN / YES / NO 三态，默认 UNKNOWN，不得默认「不存在」；
3. 任务只保存界面进度与输入草稿，核算结果仍以不可变快照为准。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from ..core.review import KEY_FACTS

FACT_UNKNOWN = "unknown"
FACT_YES = "yes"
FACT_NO = "no"

FACT_OPTIONS = (
    (FACT_UNKNOWN, "未核实"),
    (FACT_YES, "是"),
    (FACT_NO, "否"),
)

STATUS_DRAFT = "draft"
STATUS_COMPUTED = "computed"
STATUS_REVIEWED = "reviewed"
STATUS_EXPORTED = "exported"

STATUS_LABELS = {
    STATUS_DRAFT: "未完成",
    STATUS_COMPUTED: "待复核",
    STATUS_REVIEWED: "已复核",
    STATUS_EXPORTED: "已导出",
}

STEP_TITLES = (
    "新建核算",
    "添加案件与债权",
    "输入执行款",
    "自动核算",
    "人工复核",
    "导出材料",
)

BASIS_KEY_TO_LABEL: dict[str, str] = {
    "money_debt": "按判决确定的金钱债务（分段清偿加倍利息）",
    "principal": "按尚未清偿本金",
    "total": "按剩余债权总额（本金+利息+费用）",
}

BASIS_LABEL_TO_KEY: dict[str, str] = {
    "按判决确定的金钱债务（分段清偿加倍利息）": "money_debt",
    "按尚未清偿本金": "principal",
    "按剩余债权总额（本金+利息+费用）": "total",
    # 兼容历史标签
    "按剩余债权总额": "total",
}


def basis_key_from_label(label: str) -> str:
    """按显式标签到键值映射解析分配基数，禁止使用子串包含猜测。"""
    text = (label or "").strip()
    return BASIS_LABEL_TO_KEY.get(text, "money_debt")


def basis_label_from_key(key: str) -> str:
    """将分配基数键值转为统一展示标签。"""
    return BASIS_KEY_TO_LABEL.get((key or "").strip(), BASIS_KEY_TO_LABEL["money_debt"])


def new_task_id() -> str:
    """任务唯一 ID：日期 + 随机后缀，删除后重建也不会撞号。"""
    return f"TASK-{date.today().strftime('%Y%m%d')}-{uuid.uuid4().hex[:8]}"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def default_facts() -> dict[str, str]:
    return {item["field"]: FACT_UNKNOWN for item in KEY_FACTS}


@dataclass
class MobileTask:
    id: str
    name: str = ""
    debtor: str = ""
    cutoff: str = date.today().isoformat()
    amount: str = "0"
    execution_fee: str = "0"
    other_fees: str = "0"
    mode: str = "proportional"
    basis: str = "money_debt"
    fee_case_no: str = ""
    fee_offsets: bool = False
    priority_first: bool = True
    note: str = ""
    case_ids: list[str] = field(default_factory=list)
    facts: dict[str, str] = field(default_factory=default_facts)
    status: str = STATUS_DRAFT
    step: int = 1
    review_open: int = 0
    snapshot_id: str = ""
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    # ---- 第二阶段新增 ----
    asset_ids: list[str] = field(default_factory=list)          # 本次任务关联的执行标的物
    liabilities: list[dict[str, Any]] = field(default_factory=list)  # 多被执行人责任关系（LiabilityRelation.to_dict）
    unknown_fund_amount: str = "0"                              # 来源/归属尚未明确的到位款
    # ---- 第三阶段新增 ----
    fund_sources: list[dict[str, Any]] = field(default_factory=list)  # 逐笔资金来源明细（FundSource.to_dict）
    # ---- 第四阶段新增 ----
    common_fund_verified: bool = False                          # 单笔普通到账款是否已人工核实（不得因单被执行人自动为 True）
    common_fund_verification: dict[str, Any] = field(default_factory=dict)  # {actor, at, note, amount, debtor, source_name}
    common_fund_source_name: str = ""                           # 单笔普通到账具体来源说明（如银行扣划、主动履行）
    entry_mode: str = "full"                                    # 入口模式：quick（快速计算）/ full（完整计算）

    # ---------- 展示 ----------
    @property
    def display_name(self) -> str:
        return (self.name or "").strip() or f"核算 {self.id[-8:]}"

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)

    @property
    def step_label(self) -> str:
        index = min(max(self.step, 1), len(STEP_TITLES))
        return f"第 {index}/6 步 · {STEP_TITLES[index - 1]}"

    @property
    def finished(self) -> bool:
        return self.status in (STATUS_REVIEWED, STATUS_EXPORTED)

    # ---------- 关键事实 ----------
    def fact_value(self, name: str) -> str:
        value = (self.facts or {}).get(name, FACT_UNKNOWN)
        return value if value in (FACT_UNKNOWN, FACT_YES, FACT_NO) else FACT_UNKNOWN

    def facts_bool(self) -> dict[str, bool | None]:
        """转成规则引擎使用的三值：None 表示未核实。"""
        mapping = {FACT_YES: True, FACT_NO: False}
        return {name: mapping.get(self.fact_value(name)) for name in (f["field"] for f in KEY_FACTS)}

    def set_fact(self, name: str, value: str) -> None:
        if value not in (FACT_UNKNOWN, FACT_YES, FACT_NO):
            raise ValueError(f"未知的事实取值：{value}")
        self.facts = {**(self.facts or {}), name: value}
        self.touch()

    def unknown_facts(self) -> list[dict[str, str]]:
        return [item for item in KEY_FACTS if self.fact_value(item["field"]) == FACT_UNKNOWN]

    # ---------- 时间戳与序列化 ----------
    def touch(self) -> None:
        self.updated_at = _now()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "debtor": self.debtor,
            "cutoff": self.cutoff,
            "amount": self.amount,
            "execution_fee": self.execution_fee,
            "other_fees": self.other_fees,
            "mode": self.mode,
            "basis": self.basis,
            "fee_case_no": self.fee_case_no,
            "fee_offsets": self.fee_offsets,
            "priority_first": self.priority_first,
            "note": self.note,
            "case_ids": list(self.case_ids),
            "facts": dict(self.facts or {}),
            "status": self.status,
            "step": int(self.step or 1),
            "review_open": int(self.review_open or 0),
            "snapshot_id": self.snapshot_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "asset_ids": list(self.asset_ids),
            "liabilities": [dict(x) for x in (self.liabilities or [])],
            "unknown_fund_amount": str(self.unknown_fund_amount or "0"),
            "fund_sources": [dict(x) for x in (self.fund_sources or [])],
            "common_fund_verified": bool(self.common_fund_verified),
            "common_fund_verification": dict(self.common_fund_verification or {}),
            "common_fund_source_name": self.common_fund_source_name or "",
            "entry_mode": self.entry_mode if self.entry_mode in ("quick", "full") else "full",
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MobileTask":
        facts = default_facts()
        for key, value in (data.get("facts") or {}).items():
            if key in facts and value in (FACT_UNKNOWN, FACT_YES, FACT_NO):
                facts[key] = value
        mode_raw = data.get("entry_mode", "full")
        return cls(
            id=data["id"],
            name=data.get("name", ""),
            debtor=data.get("debtor", ""),
            cutoff=data.get("cutoff") or date.today().isoformat(),
            amount=str(data.get("amount", "0")),
            execution_fee=str(data.get("execution_fee", "0")),
            other_fees=str(data.get("other_fees", "0")),
            mode=data.get("mode", "proportional"),
            basis=data.get("basis", "money_debt"),
            fee_case_no=data.get("fee_case_no", ""),
            fee_offsets=bool(data.get("fee_offsets", False)),
            priority_first=bool(data.get("priority_first", True)),
            note=data.get("note", ""),
            case_ids=list(data.get("case_ids") or []),
            facts=facts,
            status=data.get("status", STATUS_DRAFT),
            step=int(data.get("step") or 1),
            review_open=int(data.get("review_open") or 0),
            snapshot_id=data.get("snapshot_id", ""),
            created_at=data.get("created_at", _now()),
            updated_at=data.get("updated_at", _now()),
            asset_ids=list(data.get("asset_ids") or []),
            liabilities=[dict(x) for x in (data.get("liabilities") or []) if isinstance(x, dict)],
            unknown_fund_amount=str(data.get("unknown_fund_amount", "0") or "0"),
            fund_sources=[dict(x) for x in (data.get("fund_sources") or []) if isinstance(x, dict)],
            common_fund_verified=bool(data.get("common_fund_verified", False)),
            common_fund_verification=dict(data.get("common_fund_verification") or {}),
            common_fund_source_name=str(data.get("common_fund_source_name", "") or ""),
            entry_mode=mode_raw if mode_raw in ("quick", "full") else "full",
        )
