"""关键法律事实的三态记录。

设计要点（对应开发纪律：不确定的法律问题不得自动得出确定结论）：

- 三态：UNKNOWN（未核实）／YES（已确认存在）／NO（已确认不存在）。
- 未核实与"确认不存在"必须区分：前者在规则求值中表现为 None，
  既不能用它触发规则，也不能用它排除规则。
- 每个事实都要能说明"谁在什么时候依据什么材料确认的"，
  因此记录说明、证明材料、确认人、确认时间。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

UNKNOWN = "unknown"
YES = "yes"
NO = "no"

STATE_LABELS = {
    UNKNOWN: "未核实",
    YES: "已确认存在",
    NO: "已确认不存在",
}

STATE_CHOICES = [UNKNOWN, YES, NO]


@dataclass(frozen=True)
class FactDefinition:
    """一项关键事实的定义：问什么、影响哪些规则。"""

    key: str
    label: str
    question: str
    rule_ids: tuple[str, ...] = ()


FACT_DEFINITIONS: tuple[FactDefinition, ...] = (
    FactDefinition(
        "bankruptcy_accepted",
        "破产申请是否已受理",
        "被执行人（企业法人）的破产申请是否已被人民法院裁定受理",
        ("R-01", "R-02", "R-10"),
    ),
    FactDefinition(
        "cross_criminal",
        "是否涉刑事裁判财产执行",
        "是否存在刑事裁判涉财产部分执行、需与本案民事执行竞合处理的情形",
        ("R-09",),
    ),
    FactDefinition(
        "other_cases_participating",
        "是否有其他执行案件参与分配",
        "是否存在其他已取得执行依据的债权人申请参与本次分配",
        ("R-01", "R-03"),
    ),
    FactDefinition(
        "distribution_started",
        "是否已启动分配程序",
        "本次是否已依法启动执行款分配程序（而非单一债权人受偿）",
        ("R-01", "R-03", "R-08"),
    ),
    FactDefinition(
        "has_priority_right",
        "是否存在优先受偿权",
        "是否有债权人主张抵押权、建设工程价款优先受偿权等优先受偿权",
        ("R-05",),
    ),
    FactDefinition(
        "security_specific_asset",
        "执行财产是否属特定担保财产",
        "拟分配的执行款是否来源于特定担保财产（影响担保物权能否就该款项优先受偿）",
        ("R-05",),
    ),
    FactDefinition(
        "double_interest_exclusion",
        "是否存在不计加倍利息期间",
        "是否存在依法不计算加倍部分债务利息的期间（如破产受理后、暂缓执行等）",
        ("R-06",),
    ),
)

FACT_KEYS: tuple[str, ...] = tuple(d.key for d in FACT_DEFINITIONS)
FACT_BY_KEY: dict[str, FactDefinition] = {d.key: d for d in FACT_DEFINITIONS}


@dataclass
class FactRecord:
    """一项事实的当前状态与核实记录。"""

    key: str
    state: str = UNKNOWN
    note: str = ""
    evidence: str = ""
    confirmed_by: str = ""
    confirmed_at: str = ""

    def __post_init__(self) -> None:
        if self.state not in STATE_CHOICES:
            raise ValueError(f"事实 {self.key} 的状态非法：{self.state}")

    @property
    def label(self) -> str:
        definition = FACT_BY_KEY.get(self.key)
        return definition.label if definition else self.key

    @property
    def state_label(self) -> str:
        return STATE_LABELS.get(self.state, self.state)

    @property
    def is_unknown(self) -> bool:
        return self.state == UNKNOWN

    @property
    def value(self) -> bool | None:
        """转换为规则求值用的三值：True / False / None。"""
        if self.state == YES:
            return True
        if self.state == NO:
            return False
        return None

    def confirm(self, state: str, *, by: str = "", note: str = "", evidence: str = "") -> None:
        """更新状态；非 UNKNOWN 时补记确认人与时间。"""
        if state not in STATE_CHOICES:
            raise ValueError(f"事实 {self.key} 的状态非法：{state}")
        self.state = state
        if note:
            self.note = note
        if evidence:
            self.evidence = evidence
        if state == UNKNOWN:
            self.confirmed_by = ""
            self.confirmed_at = ""
        else:
            self.confirmed_by = by
            self.confirmed_at = datetime.now().isoformat(timespec="seconds")

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "state": self.state,
            "state_label": self.state_label,
            "note": self.note,
            "evidence": self.evidence,
            "confirmed_by": self.confirmed_by,
            "confirmed_at": self.confirmed_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FactRecord":
        return cls(
            key=data["key"],
            state=data.get("state", UNKNOWN),
            note=data.get("note", ""),
            evidence=data.get("evidence", ""),
            confirmed_by=data.get("confirmed_by", ""),
            confirmed_at=data.get("confirmed_at", ""),
        )


def default_records() -> list[FactRecord]:
    """新建批次时全部为 UNKNOWN，不预设任何"确认不存在"。"""
    return [FactRecord(key=k) for k in FACT_KEYS]


def records_from_dicts(items: list[dict[str, Any]] | None) -> list[FactRecord]:
    """恢复记录；缺失的事实补为 UNKNOWN，不沿用任何默认结论。"""
    loaded = {i["key"]: FactRecord.from_dict(i) for i in (items or []) if i.get("key") in FACT_BY_KEY}
    return [loaded.get(k) or FactRecord(key=k) for k in FACT_KEYS]


def to_fact_values(records: list[FactRecord]) -> dict[str, bool | None]:
    """把记录转换为规则引擎使用的三值事实表。"""
    values: dict[str, bool | None] = {k: None for k in FACT_KEYS}
    for r in records:
        if r.key in values:
            values[r.key] = r.value
    return values


def unverified(records: list[FactRecord]) -> list[FactRecord]:
    return [r for r in records if r.state == UNKNOWN]


def normalize_extra(extra: dict[str, Any] | None) -> dict[str, bool | None]:
    """兼容旧调用：布尔值视为已确认，字符串状态按三态解析，缺省为 None。"""
    result: dict[str, bool | None] = {}
    for key, raw in (extra or {}).items():
        if raw is None:
            result[key] = None
        elif isinstance(raw, bool):
            result[key] = raw
        elif isinstance(raw, str):
            value = raw.strip().lower()
            if value in (YES, "true", "1", "是"):
                result[key] = True
            elif value in (NO, "false", "0", "否"):
                result[key] = False
            else:
                result[key] = None
        else:
            result[key] = None
    return result
