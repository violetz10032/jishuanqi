"""领域模型。

所有金额字段均为 Decimal，日期字段均为 datetime.date。
模型只描述"输入事实"，不承载法律结论：
是否适用某条规则、优先顺位如何排列，一律由规则引擎 + 人工确认决定。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from .money import D


def new_entity_id(prefix: str) -> str:
    """生成全局唯一的实体编号，避免同日新增或删改后主键冲突。"""
    return f"{prefix}-{date.today().strftime('%Y%m%d')}-{uuid.uuid4().hex[:8]}"

# ---- 被执行人类型 ----
DEBTOR_NATURAL = "natural_person"      # 自然人
DEBTOR_OTHER_ORG = "other_org"         # 其他组织（个人独资企业、合伙企业等）
DEBTOR_LEGAL_PERSON = "legal_person"   # 企业法人

DEBTOR_TYPE_LABELS = {
    DEBTOR_NATURAL: "自然人",
    DEBTOR_OTHER_ORG: "其他组织",
    DEBTOR_LEGAL_PERSON: "企业法人",
}

# ---- 优先权类型 ----
PRIORITY_NONE = "none"
PRIORITY_MORTGAGE = "mortgage"
PRIORITY_PLEDGE = "pledge"
PRIORITY_LIEN = "lien"
PRIORITY_CONSTRUCTION = "construction"
PRIORITY_HOME_BUYER = "home_buyer"
PRIORITY_TAX = "tax"
PRIORITY_LABOR = "labor"
PRIORITY_OTHER = "other"

PRIORITY_LABELS = {
    PRIORITY_NONE: "无优先权（普通债权）",
    PRIORITY_MORTGAGE: "抵押权",
    PRIORITY_PLEDGE: "质权",
    PRIORITY_LIEN: "留置权",
    PRIORITY_CONSTRUCTION: "建设工程价款优先受偿权",
    PRIORITY_HOME_BUYER: "商品房消费者权利",
    PRIORITY_TAX: "税收优先权",
    PRIORITY_LABOR: "职工工资等劳动债权",
    PRIORITY_OTHER: "其他优先权",
}

SECURITY_PRIORITIES = {PRIORITY_MORTGAGE, PRIORITY_PLEDGE, PRIORITY_LIEN}

# ---- 优先权审查状态 ----
PRIORITY_REVIEW_PENDING = "pending"          # 待核（默认，不得据此自动定顺位）
PRIORITY_REVIEW_CONFIRMED = "confirmed"      # 已核实成立
PRIORITY_REVIEW_REJECTED = "rejected"        # 核实后不成立
PRIORITY_REVIEW_UNDETERMINED = "undetermined"  # 条件不足，无法判断

PRIORITY_REVIEW_LABELS = {
    PRIORITY_REVIEW_PENDING: "待核查",
    PRIORITY_REVIEW_CONFIRMED: "已核实成立",
    PRIORITY_REVIEW_REJECTED: "核实不成立",
    PRIORITY_REVIEW_UNDETERMINED: "条件不足无法判断",
}

# ---- 加倍部分债务利息不计息期间 ----
EXCLUSION_BANKRUPTCY = "bankruptcy"      # 破产申请受理后
EXCLUSION_SUSPENSION = "suspension"      # 暂缓/中止执行期间
EXCLUSION_SETTLEMENT = "settlement"      # 执行和解履行期间
EXCLUSION_OTHER = "other"

EXCLUSION_TYPE_LABELS = {
    EXCLUSION_BANKRUPTCY: "破产受理后",
    EXCLUSION_SUSPENSION: "暂缓/中止执行",
    EXCLUSION_SETTLEMENT: "执行和解期间",
    EXCLUSION_OTHER: "其他法定不计息情形",
}

# ---- 执行标的物类型 ----
ASSET_HOUSE = "house"
ASSET_LAND = "land"
ASSET_VEHICLE = "vehicle"
ASSET_EQUIPMENT = "equipment"
ASSET_DEPOSIT = "deposit"
ASSET_OTHER = "other"

ASSET_TYPE_LABELS = {
    ASSET_HOUSE: "不动产（房屋）",
    ASSET_LAND: "土地使用权",
    ASSET_VEHICLE: "机动车",
    ASSET_EQUIPMENT: "机器设备",
    ASSET_DEPOSIT: "银行存款",
    ASSET_OTHER: "其他财产",
}

# ---- 清偿类型 ----
PAY_VOLUNTARY = "voluntary"   # 被执行人主动履行
PAY_SEIZURE = "seizure"       # 法院扣划、提取
PAY_AUCTION = "auction"       # 拍卖、变卖、以物抵债成交

PAY_KIND_LABELS = {
    PAY_VOLUNTARY: "主动履行",
    PAY_SEIZURE: "扣划/提取",
    PAY_AUCTION: "拍卖变卖/以物抵债",
}


def _num(value: Any) -> Decimal:
    return D(value)


@dataclass
class RateSegment:
    """一段适用固定利率规则的计息期间。

    三种利率写法互斥：
    - annual_rate：直接年利率，如 0.24 表示年 24%
    - lpr_multiple：LPR 倍数，如 1.5 表示"一年期 LPR 的 1.5 倍"
    - lpr_plus：LPR 加点，如 0.035 表示"LPR + 3.5 个百分点"
    """

    start: date
    end: date | None = None
    annual_rate: Decimal | None = None
    lpr_multiple: Decimal | None = None
    lpr_plus: Decimal | None = None
    lpr_term: str = "1y"
    label: str = ""

    def __post_init__(self) -> None:
        for name in ("annual_rate", "lpr_multiple", "lpr_plus"):
            v = getattr(self, name)
            if v is not None and not isinstance(v, Decimal):
                setattr(self, name, _num(v))
        if self.annual_rate is not None and (self.lpr_multiple is not None or self.lpr_plus is not None):
            raise ValueError("annual_rate 与 lpr_multiple/lpr_plus 不能同时设置")
        if self.lpr_multiple is not None and self.lpr_plus is not None:
            raise ValueError("lpr_multiple 与 lpr_plus 不能同时设置")
        if not self.lpr_term:
            self.lpr_term = "1y"
        if self.lpr_term not in ("1y", "5y"):
            raise ValueError(f"未知的 LPR 期限品种：{self.lpr_term}（仅支持 1y / 5y）")
        if self.end is not None and self.end < self.start:
            raise ValueError("利率分段截止日不能早于起始日")

    @property
    def mode(self) -> str:
        if self.annual_rate is not None:
            return "fixed"
        if self.lpr_multiple is not None:
            return "lpr_multiple"
        if self.lpr_plus is not None:
            return "lpr_plus"
        return "unset"

    def contains(self, day: date) -> bool:
        if day < self.start:
            return False
        if self.end is not None and day > self.end:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat() if self.end else None,
            "annual_rate": str(self.annual_rate) if self.annual_rate is not None else None,
            "lpr_multiple": str(self.lpr_multiple) if self.lpr_multiple is not None else None,
            "lpr_plus": str(self.lpr_plus) if self.lpr_plus is not None else None,
            "lpr_term": self.lpr_term,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RateSegment":
        return cls(
            start=date.fromisoformat(data["start"]),
            end=date.fromisoformat(data["end"]) if data.get("end") else None,
            annual_rate=_num(data["annual_rate"]) if data.get("annual_rate") else None,
            lpr_multiple=_num(data["lpr_multiple"]) if data.get("lpr_multiple") else None,
            lpr_plus=_num(data["lpr_plus"]) if data.get("lpr_plus") else None,
            lpr_term=data.get("lpr_term") or "1y",
            label=data.get("label", ""),
        )


@dataclass
class Payment:
    """一笔清偿事实（主动履行、扣划、拍卖变价等）。"""

    date: date
    amount: Decimal
    kind: str = PAY_VOLUNTARY
    note: str = ""

    def __post_init__(self) -> None:
        self.amount = _num(self.amount)
        if self.amount < 0:
            raise ValueError("清偿金额不能为负数")

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date.isoformat(),
            "amount": str(self.amount),
            "kind": self.kind,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Payment":
        return cls(
            date=date.fromisoformat(data["date"]),
            amount=_num(data["amount"]),
            kind=data.get("kind", PAY_VOLUNTARY),
            note=data.get("note", ""),
        )


@dataclass
class Installment:
    """一期分期履行义务。

    生效法律文书确定分期履行的，加倍部分债务利息自**每次履行期间届满之日**
    起分别计算（法释〔2014〕8 号第 2 条），不得按全案统一届满日计算。
    amount 为该期应履行的金钱债务（一般为本金部分）。
    """

    due_date: date
    amount: Decimal
    note: str = ""

    def __post_init__(self) -> None:
        self.amount = _num(self.amount)
        if self.amount < 0:
            raise ValueError("分期履行金额不能为负数")

    def to_dict(self) -> dict[str, Any]:
        return {"due_date": self.due_date.isoformat(), "amount": str(self.amount), "note": self.note}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Installment":
        return cls(
            due_date=date.fromisoformat(data["due_date"]),
            amount=_num(data.get("amount", "0")),
            note=data.get("note", ""),
        )


@dataclass
class DoubleInterestExclusion:
    """依法不计算加倍部分债务利息的一段期间。

    未标注为"已核实成立"的期间一律不扣除，并在核算提示与复核中披露，
    避免把尚待确认的法律判断直接变成少算利息的结果。
    end 为空表示持续到核算截止日。
    """

    start: date
    end: date | None = None
    exclusion_type: str = EXCLUSION_OTHER
    legal_basis: str = ""
    evidence_reference: str = ""
    review_status: str = PRIORITY_REVIEW_PENDING
    note: str = ""

    def __post_init__(self) -> None:
        if self.end is not None and self.end < self.start:
            raise ValueError("不计息期间的截止日不能早于起始日")
        if self.review_status not in PRIORITY_REVIEW_LABELS:
            raise ValueError(f"未知的审查状态：{self.review_status}")

    @property
    def type_label(self) -> str:
        return EXCLUSION_TYPE_LABELS.get(self.exclusion_type, self.exclusion_type)

    def covers(self, day: date, cutoff: date) -> bool:
        last = self.end or cutoff
        return self.start <= day <= last

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat() if self.end else None,
            "exclusion_type": self.exclusion_type,
            "exclusion_type_label": self.type_label,
            "legal_basis": self.legal_basis,
            "evidence_reference": self.evidence_reference,
            "review_status": self.review_status,
            "review_status_label": PRIORITY_REVIEW_LABELS.get(self.review_status, self.review_status),
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DoubleInterestExclusion":
        return cls(
            start=date.fromisoformat(data["start"]),
            end=date.fromisoformat(data["end"]) if data.get("end") else None,
            exclusion_type=data.get("exclusion_type", EXCLUSION_OTHER),
            legal_basis=data.get("legal_basis", ""),
            evidence_reference=data.get("evidence_reference", ""),
            review_status=data.get("review_status", PRIORITY_REVIEW_PENDING),
            note=data.get("note", ""),
        )


@dataclass
class Asset:
    """一项执行标的物（具体财产）。

    优先权必须落到具体标的物上：抵押权、建设工程价款优先受偿权等只在该财产的
    变价款范围内优先，不同财产的优先权不得直接混合排序。
    """

    asset_id: str
    asset_name: str
    case_id: str = ""
    asset_type: str = ASSET_OTHER
    appraisal_value: Decimal | None = None
    disposal_amount: Decimal | None = None
    disposal_date: date | None = None
    notes: str = ""

    def __post_init__(self) -> None:
        for name in ("appraisal_value", "disposal_amount"):
            v = getattr(self, name)
            if v is not None:
                v = _num(v)
                if v < 0:
                    raise ValueError("标的物评估值、处置金额不能为负数")
                setattr(self, name, v)
        if not self.asset_id:
            raise ValueError("标的物编号不能为空")

    @property
    def type_label(self) -> str:
        return ASSET_TYPE_LABELS.get(self.asset_type, self.asset_type)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "asset_name": self.asset_name,
            "case_id": self.case_id,
            "asset_type": self.asset_type,
            "asset_type_label": self.type_label,
            "appraisal_value": str(self.appraisal_value) if self.appraisal_value is not None else None,
            "disposal_amount": str(self.disposal_amount) if self.disposal_amount is not None else None,
            "disposal_date": self.disposal_date.isoformat() if self.disposal_date else None,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Asset":
        return cls(
            asset_id=data["asset_id"],
            asset_name=data.get("asset_name", ""),
            case_id=data.get("case_id", ""),
            asset_type=data.get("asset_type", ASSET_OTHER),
            appraisal_value=_num(data["appraisal_value"]) if data.get("appraisal_value") else None,
            disposal_amount=_num(data["disposal_amount"]) if data.get("disposal_amount") else None,
            disposal_date=date.fromisoformat(data["disposal_date"]) if data.get("disposal_date") else None,
            notes=data.get("notes", ""),
        )


@dataclass
class Priority:
    """优先权事实。

    secured_amount 是"优先受偿限额"，即就该标的物可以优先拿到的上限；
    未填则视为与债权剩余额相同（需人工确认）。
    asset_id 指向具体执行标的物：优先权只在对应财产的变价款范围内优先。
    """

    type: str = PRIORITY_NONE
    secured_amount: Decimal | None = None
    subject: str = ""          # 担保物 / 工程名称
    registered: bool | None = None   # 是否已办理登记
    rank: int | None = None    # 人工指定的顺位，None 表示按规则配置
    note: str = ""
    asset_id: str = ""         # 关联的执行标的物编号，空表示未归属
    scope: str = ""            # 优先受偿范围说明
    establishment_date: date | None = None
    registration_date: date | None = None
    evidence_reference: str = ""
    legal_basis: str = ""
    review_status: str = PRIORITY_REVIEW_PENDING

    def __post_init__(self) -> None:
        if self.secured_amount is not None:
            self.secured_amount = _num(self.secured_amount)
        if self.review_status not in PRIORITY_REVIEW_LABELS:
            raise ValueError(f"未知的优先权审查状态：{self.review_status}")

    @property
    def is_none(self) -> bool:
        return self.type in ("", PRIORITY_NONE)

    @property
    def is_security(self) -> bool:
        return self.type in SECURITY_PRIORITIES

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "secured_amount": str(self.secured_amount) if self.secured_amount is not None else None,
            "subject": self.subject,
            "registered": self.registered,
            "rank": self.rank,
            "note": self.note,
            "asset_id": self.asset_id,
            "scope": self.scope,
            "establishment_date": self.establishment_date.isoformat() if self.establishment_date else None,
            "registration_date": self.registration_date.isoformat() if self.registration_date else None,
            "evidence_reference": self.evidence_reference,
            "legal_basis": self.legal_basis,
            "review_status": self.review_status,
            "review_status_label": PRIORITY_REVIEW_LABELS.get(self.review_status, self.review_status),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Priority":
        return cls(
            type=data.get("type", PRIORITY_NONE),
            secured_amount=_num(data["secured_amount"]) if data.get("secured_amount") else None,
            subject=data.get("subject", ""),
            registered=data.get("registered"),
            rank=data.get("rank"),
            note=data.get("note", ""),
            asset_id=data.get("asset_id", ""),
            scope=data.get("scope", ""),
            establishment_date=date.fromisoformat(data["establishment_date"]) if data.get("establishment_date") else None,
            registration_date=date.fromisoformat(data["registration_date"]) if data.get("registration_date") else None,
            evidence_reference=data.get("evidence_reference", ""),
            legal_basis=data.get("legal_basis", ""),
            review_status=data.get("review_status", PRIORITY_REVIEW_PENDING),
        )


@dataclass
class Claim:
    """一条债权（对应一个申请执行人 / 一份执行依据中的一项给付）。"""

    id: str
    creditor: str
    principal: Decimal = Decimal("0")
    court_costs: Decimal = Decimal("0")
    fixed_interest: Decimal = Decimal("0")
    fixed_interest_date: date | None = None
    rate_segments: list[RateSegment] = field(default_factory=list)
    interest_start: date | None = None
    interest_end: date | None = None
    payments: list[Payment] = field(default_factory=list)
    installments: list[Installment] = field(default_factory=list)
    double_exclusions: list[DoubleInterestExclusion] = field(default_factory=list)
    priority: Priority = field(default_factory=Priority)
    note: str = ""
    interest_base_fixed: bool = False

    def __post_init__(self) -> None:
        for name in ("principal", "court_costs", "fixed_interest"):
            setattr(self, name, _num(getattr(self, name)))

    def sorted_payments(self) -> list[Payment]:
        return sorted(self.payments, key=lambda p: p.date)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "creditor": self.creditor,
            "principal": str(self.principal),
            "court_costs": str(self.court_costs),
            "fixed_interest": str(self.fixed_interest),
            "fixed_interest_date": self.fixed_interest_date.isoformat() if self.fixed_interest_date else None,
            "rate_segments": [s.to_dict() for s in self.rate_segments],
            "interest_start": self.interest_start.isoformat() if self.interest_start else None,
            "interest_end": self.interest_end.isoformat() if self.interest_end else None,
            "payments": [p.to_dict() for p in self.payments],
            "installments": [i.to_dict() for i in self.installments],
            "double_exclusions": [e.to_dict() for e in self.double_exclusions],
            "priority": self.priority.to_dict(),
            "note": self.note,
            "interest_base_fixed": self.interest_base_fixed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Claim":
        return cls(
            id=data["id"],
            creditor=data.get("creditor", ""),
            principal=_num(data.get("principal", "0")),
            court_costs=_num(data.get("court_costs", "0")),
            fixed_interest=_num(data.get("fixed_interest", "0")),
            fixed_interest_date=date.fromisoformat(data["fixed_interest_date"]) if data.get("fixed_interest_date") else None,
            rate_segments=[RateSegment.from_dict(s) for s in data.get("rate_segments", [])],
            interest_start=date.fromisoformat(data["interest_start"]) if data.get("interest_start") else None,
            interest_end=date.fromisoformat(data["interest_end"]) if data.get("interest_end") else None,
            payments=[Payment.from_dict(p) for p in data.get("payments", [])],
            installments=[Installment.from_dict(i) for i in data.get("installments", [])],
            double_exclusions=[
                DoubleInterestExclusion.from_dict(e) for e in data.get("double_exclusions", [])
            ],
            priority=Priority.from_dict(data.get("priority") or {}),
            note=data.get("note", ""),
            interest_base_fixed=bool(data.get("interest_base_fixed", False)),
        )


@dataclass
class Case:
    """一个执行案件。"""

    id: str
    case_no: str
    debtor: str = ""
    debtor_type: str = DEBTOR_NATURAL
    court: str = ""
    judgment_no: str = ""
    effective_date: date | None = None
    perform_days: int = 0
    expiry_date: date | None = None       # 履行期限届满日
    measure_date: date | None = None      # 执行措施（查封/扣押/冻结）日期
    execution_fee: Decimal = Decimal("0")
    claims: list[Claim] = field(default_factory=list)
    assets: list[Asset] = field(default_factory=list)
    note: str = ""

    def __post_init__(self) -> None:
        self.execution_fee = _num(self.execution_fee)

    @property
    def creditor_names(self) -> list[str]:
        return [c.creditor for c in self.claims]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "case_no": self.case_no,
            "debtor": self.debtor,
            "debtor_type": self.debtor_type,
            "court": self.court,
            "judgment_no": self.judgment_no,
            "effective_date": self.effective_date.isoformat() if self.effective_date else None,
            "perform_days": self.perform_days,
            "expiry_date": self.expiry_date.isoformat() if self.expiry_date else None,
            "measure_date": self.measure_date.isoformat() if self.measure_date else None,
            "execution_fee": str(self.execution_fee),
            "claims": [c.to_dict() for c in self.claims],
            "assets": [a.to_dict() for a in self.assets],
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Case":
        return cls(
            id=data["id"],
            case_no=data.get("case_no", ""),
            debtor=data.get("debtor", ""),
            debtor_type=data.get("debtor_type", DEBTOR_NATURAL),
            court=data.get("court", ""),
            judgment_no=data.get("judgment_no", ""),
            effective_date=date.fromisoformat(data["effective_date"]) if data.get("effective_date") else None,
            perform_days=int(data.get("perform_days") or 0),
            expiry_date=date.fromisoformat(data["expiry_date"]) if data.get("expiry_date") else None,
            measure_date=date.fromisoformat(data["measure_date"]) if data.get("measure_date") else None,
            execution_fee=_num(data.get("execution_fee", "0")),
            claims=[Claim.from_dict(c) for c in data.get("claims", [])],
            assets=[Asset.from_dict(a) for a in data.get("assets", [])],
            note=data.get("note", ""),
        )

    def resolved_expiry_date(self) -> date | None:
        """优先使用直接录入的届满日；否则由生效日 + 履行天数推算。"""
        if self.expiry_date:
            return self.expiry_date
        if self.effective_date:
            from .calendar_utils import expiry_deadline

            return expiry_deadline(self.effective_date, self.perform_days)
        return None
