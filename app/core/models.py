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

from .money import D, ZERO, q2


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

# ---- 清偿类型 ----
PAY_VOLUNTARY = "voluntary"   # 被执行人主动履行
PAY_SEIZURE = "seizure"       # 法院扣划、提取
PAY_AUCTION = "auction"       # 拍卖、变卖、以物抵债成交

PAY_KIND_LABELS = {
    PAY_VOLUNTARY: "主动履行",
    PAY_SEIZURE: "扣划/提取",
    PAY_AUCTION: "拍卖变卖/以物抵债",
}

# ---- 执行标的物类型 ----
ASSET_REAL_ESTATE = "real_estate"
ASSET_VEHICLE = "vehicle"
ASSET_EQUITY = "equity"
ASSET_RECEIVABLE = "receivable"
ASSET_DEPOSIT = "deposit"
ASSET_OTHER = "other"

ASSET_TYPE_LABELS = {
    ASSET_REAL_ESTATE: "不动产（房产等）",
    ASSET_VEHICLE: "车辆、船舶、航空器",
    ASSET_EQUITY: "股权、股票、合伙份额",
    ASSET_RECEIVABLE: "应收账款、到期债权",
    ASSET_DEPOSIT: "存款、理财产品",
    ASSET_OTHER: "其他财产",
}

# ---- 执行标的物处置状态 ----
ASSET_STATUS_PENDING = "pending"          # 待处置
ASSET_STATUS_DISPOSING = "disposing"      # 处置中（评估、拍卖进行中）
ASSET_STATUS_DISPOSED = "disposed"        # 已成交/变价，款项尚未到账
ASSET_STATUS_RECEIVED = "received"        # 处置款已到账
ASSET_STATUS_FAILED = "failed"            # 流拍/未成交，无处置款
ASSET_STATUS_UNKNOWN = "unknown"          # 未核实

ASSET_STATUS_LABELS = {
    ASSET_STATUS_PENDING: "待处置",
    ASSET_STATUS_DISPOSING: "处置中",
    ASSET_STATUS_DISPOSED: "已成交待收款",
    ASSET_STATUS_RECEIVED: "款项已到账",
    ASSET_STATUS_FAILED: "流拍/未成交",
    ASSET_STATUS_UNKNOWN: "未核实",
}

# ---- 多被执行人责任关系 ----
LIABILITY_SOLE = "sole"                    # 单独承担责任（各自以自身财产承担，不合并分配）
LIABILITY_JOINT = "joint"                  # 共同承担责任（共同共有财产 / 共同债务）
LIABILITY_JOINT_SEVERAL = "joint_several"  # 连带责任
LIABILITY_GUARANTEE = "guarantee"          # 保证责任（保证人在限额内承担责任）
LIABILITY_UNKNOWN = "unknown"              # 责任关系不明 / 待核实

LIABILITY_LABELS = {
    LIABILITY_SOLE: "单独承担责任",
    LIABILITY_JOINT: "共同承担责任",
    LIABILITY_JOINT_SEVERAL: "连带责任",
    LIABILITY_GUARANTEE: "保证责任",
    LIABILITY_UNKNOWN: "责任关系不明（待核实）",
}

# 可合并分配资金池的责任类型：只有经人工核对确认的共同/连带关系才允许合并
POOLED_LIABILITY_TYPES = (LIABILITY_JOINT, LIABILITY_JOINT_SEVERAL)
# 各自独立、资金不得互相混同的责任类型
SEPARATE_LIABILITY_TYPES = (LIABILITY_SOLE, LIABILITY_GUARANTEE)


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
    is_continuous_penalty: bool = False  # 按比率连续计算的违约金（内部办案参考：不计入加倍利息基数）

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
        self.is_continuous_penalty = bool(self.is_continuous_penalty)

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
            "is_continuous_penalty": self.is_continuous_penalty,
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
            is_continuous_penalty=bool(data.get("is_continuous_penalty", False)),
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


# ---- 执行款来源类型 ----
FUND_SOURCE_COMMON = "common"    # 权属明确、可直接进入普通分配资金池的款项（扣划、主动履行等）
FUND_SOURCE_ASSET = "asset"      # 标的物处置款（由 asset_id 关联，金额取标的物实际到账额）
FUND_SOURCE_UNKNOWN = "unknown"  # 来源或归属尚未明确，不得直接参与分配

FUND_SOURCE_LABELS = {
    FUND_SOURCE_COMMON: "权属明确的普通到账款项",
    FUND_SOURCE_ASSET: "执行标的物处置款",
    FUND_SOURCE_UNKNOWN: "来源/归属尚未明确的款项",
}


# ---- 执行款核实状态 ----
FUND_VERIFY_VERIFIED = "verified"        # 已人工核实
FUND_VERIFY_UNVERIFIED = "unverified"    # 待人工核实
FUND_VERIFY_UNKNOWN = "unknown"          # 来源/归属不明

FUND_VERIFY_LABELS = {
    FUND_VERIFY_VERIFIED: "已核实",
    FUND_VERIFY_UNVERIFIED: "待核实",
    FUND_VERIFY_UNKNOWN: "来源/归属不明",
}


@dataclass
class FundSource:
    """本次到位执行款的来源明细。

    每笔资金至少记录：金额、来源、对应被执行人、对应执行标的物（如有）、核实状态。
    来源不明的款项不进入任何分配池，只计入"待核实"，并由复核阻断正式导出。
    """

    source_id: str
    source_type: str = FUND_SOURCE_COMMON
    amount: Decimal = Decimal("0")
    asset_id: str = ""
    debtor: str = ""
    note: str = ""
    source_name: str = ""
    verified: bool = False
    verification: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.source_type not in FUND_SOURCE_LABELS:
            raise ValueError(f"未知的执行款来源类型：{self.source_type}")
        self.amount = _num(self.amount)
        if self.amount < 0:
            raise ValueError("执行款来源金额不能为负数")
        self.asset_id = (self.asset_id or "").strip()
        self.debtor = (self.debtor or "").strip()
        self.source_name = (self.source_name or "").strip()
        self.verification = dict(self.verification or {})
        if self.source_type == FUND_SOURCE_UNKNOWN:
            # 来源或归属不明的款项不得标记为已核实
            self.verified = False

    @property
    def type_label(self) -> str:
        return FUND_SOURCE_LABELS.get(self.source_type, self.source_type)

    @property
    def verify_status(self) -> str:
        if self.source_type == FUND_SOURCE_UNKNOWN:
            return FUND_VERIFY_UNKNOWN
        return FUND_VERIFY_VERIFIED if self.verified else FUND_VERIFY_UNVERIFIED

    @property
    def verify_status_label(self) -> str:
        return FUND_VERIFY_LABELS.get(self.verify_status, self.verify_status)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "source_type": self.source_type,
            "source_type_label": self.type_label,
            "source_name": self.source_name,
            "amount": str(self.amount),
            "asset_id": self.asset_id,
            "debtor": self.debtor,
            "verified": self.verified,
            "verify_status": self.verify_status,
            "verify_status_label": self.verify_status_label,
            "verification": dict(self.verification),
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FundSource":
        return cls(
            source_id=data["source_id"],
            source_type=data.get("source_type", FUND_SOURCE_COMMON),
            amount=_num(data.get("amount", "0")),
            asset_id=data.get("asset_id", ""),
            debtor=data.get("debtor", ""),
            note=data.get("note", ""),
            source_name=data.get("source_name", ""),
            verified=bool(data.get("verified", False)),
            verification=dict(data.get("verification") or {}),
        )


@dataclass
class AssetExpense:
    """执行标的物处置过程中在标的物层面优先扣除的费用（评估费、拍卖辅助费、过户税费等）。"""

    name: str
    amount: Decimal = Decimal("0")
    note: str = ""

    def __post_init__(self) -> None:
        self.amount = _num(self.amount)
        if self.amount < 0:
            raise ValueError("标的物处置费用不能为负数")

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "amount": str(self.amount), "note": self.note}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AssetExpense":
        return cls(name=data.get("name", ""), amount=_num(data.get("amount", "0")), note=data.get("note", ""))


# ---- 标的物权属情形（共同财产 / 第三人担保不得自动推断）----
ASSET_OWNER_DEBTOR = "debtor"             # 被执行人单独财产
ASSET_OWNER_CO_OWNED = "co_owned"         # 共同财产 / 共有财产（须人工核实份额）
ASSET_OWNER_THIRD_PARTY = "third_party"   # 第三人提供担保财产（须人工核实担保范围）
ASSET_OWNER_UNKNOWN = "unknown"           # 权属不明（待核实）

ASSET_OWNER_LABELS = {
    ASSET_OWNER_DEBTOR: "被执行人单独财产",
    ASSET_OWNER_CO_OWNED: "共同财产/共有财产（需核实份额）",
    ASSET_OWNER_THIRD_PARTY: "第三人提供担保财产（需核实担保关系）",
    ASSET_OWNER_UNKNOWN: "权属不明（待核实）",
}


@dataclass
class EnforcementAsset:
    """执行标的物（独立数据模型）。

    一个分配任务可以存在多个标的物；一个标的物可以关联多个案件/债权；
    每项抵押权、质权等优先权通过 ``asset_id`` 关联到具体标的物，
    分配时按标的物分别计算处置款、费用、优先受偿与剩余款项，
    不同标的物上的优先权不得合并为同一个全局优先队列。

    金额一律 Decimal；未填写/未核实使用 None，不能默认按 0 处理。
    """

    asset_id: str
    asset_name: str
    asset_type: str = ASSET_OTHER
    debtor: str = ""                              # 财产归属的被执行人
    appraisal_amount: Decimal | None = None       # 评估价
    disposal_amount: Decimal | None = None        # 成交价 / 变价金额
    actual_received_amount: Decimal | None = None  # 实际到账处置款
    disposal_date: date | None = None
    execution_case_ids: list[str] = field(default_factory=list)  # 处置所依据的执行案件
    expense_items: list[AssetExpense] = field(default_factory=list)
    status: str = ASSET_STATUS_UNKNOWN
    remainder_to_common: bool | None = None       # 剩余款项是否并入普通分配资金池（None=未确认）
    verified: bool = False                        # 标的物及处置款信息是否经人工核对
    verification: dict[str, str] = field(default_factory=dict)
    note: str = ""
    ownership_type: str = ASSET_OWNER_DEBTOR      # 权属情形：单独 / 共同财产 / 第三人担保 / 权属不明
    owner_name: str = ""                          # 共有权人或第三人物保人名称
    share_confirmed: bool = False                 # 共有份额或第三人担保关系是否经人工核实确认
    ownership_note: str = ""                      # 权属及份额/担保核实说明

    def __post_init__(self) -> None:
        for name in ("appraisal_amount", "disposal_amount", "actual_received_amount"):
            value = getattr(self, name)
            if value is not None:
                setattr(self, name, _num(value))
                if getattr(self, name) < 0:
                    raise ValueError("标的物金额不能为负数")
        if self.asset_type not in ASSET_TYPE_LABELS:
            self.asset_type = ASSET_OTHER
        if self.status not in ASSET_STATUS_LABELS:
            self.status = ASSET_STATUS_UNKNOWN
        if self.ownership_type not in ASSET_OWNER_LABELS:
            self.ownership_type = ASSET_OWNER_UNKNOWN
        self.debtor = (self.debtor or "").strip()
        self.owner_name = (self.owner_name or "").strip()
        self.ownership_note = (self.ownership_note or "").strip()
        self.execution_case_ids = list(self.execution_case_ids or [])
        self.expense_items = [
            item if isinstance(item, AssetExpense) else AssetExpense.from_dict(item)
            for item in (self.expense_items or [])
        ]

    @property
    def type_label(self) -> str:
        return ASSET_TYPE_LABELS.get(self.asset_type, self.asset_type)

    @property
    def status_label(self) -> str:
        return ASSET_STATUS_LABELS.get(self.status, self.status)

    @property
    def ownership_label(self) -> str:
        return ASSET_OWNER_LABELS.get(self.ownership_type, self.ownership_type)

    @property
    def expense_total(self) -> Decimal:
        return q2(sum((item.amount for item in self.expense_items), ZERO))

    @property
    def net_proceeds(self) -> Decimal | None:
        """标的物净处置款 = 实际到账 − 标的物层面费用；到账金额未填写时返回 None。"""
        if self.actual_received_amount is None:
            return None
        net = q2(self.actual_received_amount - self.expense_total)
        return net if net > ZERO else ZERO

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "asset_name": self.asset_name,
            "asset_type": self.asset_type,
            "debtor": self.debtor,
            "appraisal_amount": str(self.appraisal_amount) if self.appraisal_amount is not None else None,
            "disposal_amount": str(self.disposal_amount) if self.disposal_amount is not None else None,
            "actual_received_amount": (
                str(self.actual_received_amount) if self.actual_received_amount is not None else None
            ),
            "disposal_date": self.disposal_date.isoformat() if self.disposal_date else None,
            "execution_case_ids": list(self.execution_case_ids),
            "expense_items": [item.to_dict() for item in self.expense_items],
            "status": self.status,
            "status_label": self.status_label,
            "remainder_to_common": self.remainder_to_common,
            "verified": self.verified,
            "verification": dict(self.verification),
            "note": self.note,
            "ownership_type": self.ownership_type,
            "ownership_label": self.ownership_label,
            "owner_name": self.owner_name,
            "share_confirmed": self.share_confirmed,
            "ownership_note": self.ownership_note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EnforcementAsset":
        remainder = data.get("remainder_to_common")
        return cls(
            asset_id=data["asset_id"],
            asset_name=data.get("asset_name", ""),
            asset_type=data.get("asset_type", ASSET_OTHER),
            debtor=data.get("debtor", ""),
            appraisal_amount=_num(data["appraisal_amount"]) if data.get("appraisal_amount") not in (None, "") else None,
            disposal_amount=_num(data["disposal_amount"]) if data.get("disposal_amount") not in (None, "") else None,
            actual_received_amount=(
                _num(data["actual_received_amount"]) if data.get("actual_received_amount") not in (None, "") else None
            ),
            disposal_date=date.fromisoformat(data["disposal_date"]) if data.get("disposal_date") else None,
            execution_case_ids=list(data.get("execution_case_ids") or []),
            expense_items=[AssetExpense.from_dict(i) for i in (data.get("expense_items") or [])],
            status=data.get("status", ASSET_STATUS_UNKNOWN),
            remainder_to_common=remainder if isinstance(remainder, bool) else None,
            verified=bool(data.get("verified", False)),
            verification=dict(data.get("verification") or {}),
            note=data.get("note", ""),
            ownership_type=data.get("ownership_type", ASSET_OWNER_DEBTOR),
            owner_name=data.get("owner_name", ""),
            share_confirmed=bool(data.get("share_confirmed", False)),
            ownership_note=data.get("ownership_note", ""),
        )


@dataclass
class LiabilityRelation:
    """多被执行人之间的责任关系。

    责任类型、责任范围、共同执行依据均由承办人根据执行依据录入或确认，
    系统不得仅凭案件名称、案号或被执行人姓名自动推断。
    """

    id: str
    liability_type: str = LIABILITY_UNKNOWN
    debtors: list[str] = field(default_factory=list)   # 承担该责任的主体（保证责任时为保证人）
    principal_debtor: str = ""                         # 主债务人（仅保证责任填写）
    basis: str = ""                                    # 执行依据文号 / 共同执行依据
    scope_note: str = ""                               # 责任范围说明
    limit_amount: Decimal | None = None                # 责任限额（保证责任必填）
    asset_ids: list[str] = field(default_factory=list)  # 责任财产范围（空=未限定）
    verified: bool = False
    verification: dict[str, str] = field(default_factory=dict)
    note: str = ""

    def __post_init__(self) -> None:
        if self.liability_type not in LIABILITY_LABELS:
            raise ValueError(f"未知的责任关系类型：{self.liability_type}")
        self.debtors = [str(d).strip() for d in (self.debtors or []) if str(d).strip()]
        self.principal_debtor = (self.principal_debtor or "").strip()
        if self.limit_amount is not None:
            self.limit_amount = _num(self.limit_amount)
            if self.limit_amount < 0:
                raise ValueError("责任限额不能为负数")
        self.asset_ids = list(self.asset_ids or [])

    @property
    def type_label(self) -> str:
        return LIABILITY_LABELS.get(self.liability_type, self.liability_type)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "liability_type": self.liability_type,
            "liability_label": self.type_label,
            "debtors": list(self.debtors),
            "principal_debtor": self.principal_debtor,
            "basis": self.basis,
            "scope_note": self.scope_note,
            "limit_amount": str(self.limit_amount) if self.limit_amount is not None else None,
            "asset_ids": list(self.asset_ids),
            "verified": self.verified,
            "verification": dict(self.verification),
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LiabilityRelation":
        return cls(
            id=data["id"],
            liability_type=data.get("liability_type", LIABILITY_UNKNOWN),
            debtors=list(data.get("debtors") or []),
            principal_debtor=data.get("principal_debtor", ""),
            basis=data.get("basis", ""),
            scope_note=data.get("scope_note", ""),
            limit_amount=_num(data["limit_amount"]) if data.get("limit_amount") not in (None, "") else None,
            asset_ids=list(data.get("asset_ids") or []),
            verified=bool(data.get("verified", False)),
            verification=dict(data.get("verification") or {}),
            note=data.get("note", ""),
        )


@dataclass
class Priority:
    """优先权事实。

    secured_amount 是"优先受偿限额"，即就该标的物可以优先拿到的上限；
    未填则视为与债权剩余额相同（需人工确认）。
    优先权必须通过 asset_id 关联到具体执行标的物，subject 仅作文字描述，
    不能用于识别标的物。
    """

    type: str = PRIORITY_NONE
    secured_amount: Decimal | None = None
    subject: str = ""          # 担保物 / 工程名称（仅文字描述）
    registered: bool | None = None   # 是否已办理登记
    rank: int | None = None    # 人工指定的顺位，None 表示按规则配置（正式分配前必须明确）
    note: str = ""
    asset_id: str = ""         # 关联的执行标的物编号（EnforcementAsset.asset_id）
    registration_date: date | None = None  # 登记日期
    scope: str = ""            # 权利范围（担保合同/判决主文确定的范围）
    verified: bool = False     # 优先权类型、标的物、顺位、登记及限额是否经人工核对
    verification: dict[str, str] = field(default_factory=dict)
    holder: str = ""           # 优先权主体（留空默认与债权人一致；若不一致须人工核实）
    third_party_security: bool = False  # 是否涉及第三人提供担保（不得自动推断，须人工核实）
    overdue_unclaimed: bool = False     # 已知优先权人逾期未申请（内部办案参考：份额预留、不列为发放）

    def __post_init__(self) -> None:
        if self.secured_amount is not None:
            self.secured_amount = _num(self.secured_amount)
            if self.secured_amount < 0:
                raise ValueError("优先受偿限额不能为负数")
        self.asset_id = (self.asset_id or "").strip()
        self.scope = self.scope or ""
        self.holder = (self.holder or "").strip()
        self.third_party_security = bool(self.third_party_security)
        self.overdue_unclaimed = bool(self.overdue_unclaimed)
        self.verification = dict(self.verification or {})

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
            "registration_date": self.registration_date.isoformat() if self.registration_date else None,
            "scope": self.scope,
            "verified": self.verified,
            "verification": dict(self.verification),
            "holder": self.holder,
            "third_party_security": self.third_party_security,
            "overdue_unclaimed": self.overdue_unclaimed,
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
            registration_date=date.fromisoformat(data["registration_date"]) if data.get("registration_date") else None,
            scope=data.get("scope", ""),
            verified=bool(data.get("verified", False)),
            verification=dict(data.get("verification") or {}),
            holder=data.get("holder", ""),
            third_party_security=bool(data.get("third_party_security", False)),
            overdue_unclaimed=bool(data.get("overdue_unclaimed", False)),
        )


@dataclass
class ExclusionPeriod:
    """加倍部分债务利息排除区间（闭区间 [start, end]，法释〔2014〕8 号第 3 条）。"""

    start: date
    end: date
    reason: str = ""

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError("排除区间截止日不能早于起始日")
        self.reason = (self.reason or "").strip()

    def contains(self, day: date) -> bool:
        return self.start <= day <= self.end

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ExclusionPeriod":
        return cls(
            start=date.fromisoformat(data["start"]),
            end=date.fromisoformat(data["end"]),
            reason=data.get("reason", ""),
        )


# ---- 借贷类型（内部办案参考：法〔执〕明传〔2026〕3号 第16条利率上限截断） ----
LENDING_NONE = ""
LENDING_PRIVATE = "private_lending"
LENDING_FINANCIAL = "financial_loan"
LENDING_TYPE_LABELS = {
    LENDING_NONE: "不适用/普通案件",
    LENDING_PRIVATE: "民间借贷",
    LENDING_FINANCIAL: "金融借款",
}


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
    priority: Priority = field(default_factory=Priority)
    note: str = ""
    interest_base_fixed: bool = False
    double_exclusions: list[ExclusionPeriod] = field(default_factory=list)
    interest_stop_date: date | None = None  # 全部利息停止日（不含当日，自该日起停止计息）
    is_guarantee_claim: bool = False        # 是否属担保债务（内部办案参考：主债务人破产受理后停息）
    principal_debtor_bankruptcy_date: date | None = None  # 主债务人破产受理日（不含当日）
    lending_type: str = LENDING_NONE        # 民间借贷 / 金融借款（内部办案参考：利率上限截断）
    interest_cap_annual_rate: Decimal | None = None  # 一般利息+加倍利息年化上限（小数，如 0.24 表示 24%）
    interest_cap_day_basis: int | None = None        # 上限折算日基数（None 沿用全局 / 360 / 365）
    fixed_penalty: Decimal = Decimal("0")            # 固定数额违约金（内部办案参考：计入加倍利息基数）
    continuous_penalty: Decimal = Decimal("0")       # 按比率连续计算的违约金已核算额（不计入加倍利息基数）

    def __post_init__(self) -> None:
        for name in ("principal", "court_costs", "fixed_interest", "fixed_penalty", "continuous_penalty"):
            val = _num(getattr(self, name))
            if name in ("fixed_penalty", "continuous_penalty") and val < 0:
                raise ValueError("违约金金额不能为负数")
            setattr(self, name, val)
        self.double_exclusions = [
            e if isinstance(e, ExclusionPeriod) else ExclusionPeriod.from_dict(e)
            for e in (self.double_exclusions or [])
        ]
        self.lending_type = (self.lending_type or "").strip()
        if self.lending_type not in LENDING_TYPE_LABELS:
            raise ValueError(f"未知的借贷类型：{self.lending_type}")
        if self.interest_cap_annual_rate is not None:
            self.interest_cap_annual_rate = _num(self.interest_cap_annual_rate)
            if self.interest_cap_annual_rate < 0:
                raise ValueError("利率上限年利率不能为负数")
        if self.interest_cap_day_basis not in (None, 360, 365):
            raise ValueError(f"未知的上限折算日基数：{self.interest_cap_day_basis}（仅支持 360 / 365 或留空）")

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
            "priority": self.priority.to_dict(),
            "note": self.note,
            "interest_base_fixed": self.interest_base_fixed,
            "double_exclusions": [e.to_dict() for e in self.double_exclusions],
            "interest_stop_date": self.interest_stop_date.isoformat() if self.interest_stop_date else None,
            "is_guarantee_claim": bool(self.is_guarantee_claim),
            "principal_debtor_bankruptcy_date": (
                self.principal_debtor_bankruptcy_date.isoformat() if self.principal_debtor_bankruptcy_date else None
            ),
            "lending_type": self.lending_type,
            "interest_cap_annual_rate": (
                str(self.interest_cap_annual_rate) if self.interest_cap_annual_rate is not None else None
            ),
            "interest_cap_day_basis": self.interest_cap_day_basis,
            "fixed_penalty": str(self.fixed_penalty),
            "continuous_penalty": str(self.continuous_penalty),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Claim":
        cap_basis_raw = data.get("interest_cap_day_basis")
        cap_basis = int(cap_basis_raw) if cap_basis_raw not in (None, "") else None
        cap_rate_raw = data.get("interest_cap_annual_rate")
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
            priority=Priority.from_dict(data.get("priority") or {}),
            note=data.get("note", ""),
            interest_base_fixed=bool(data.get("interest_base_fixed", False)),
            double_exclusions=[ExclusionPeriod.from_dict(e) for e in (data.get("double_exclusions") or [])],
            interest_stop_date=date.fromisoformat(data["interest_stop_date"]) if data.get("interest_stop_date") else None,
            is_guarantee_claim=bool(data.get("is_guarantee_claim", False)),
            principal_debtor_bankruptcy_date=(
                date.fromisoformat(data["principal_debtor_bankruptcy_date"])
                if data.get("principal_debtor_bankruptcy_date")
                else None
            ),
            lending_type=data.get("lending_type", LENDING_NONE) or LENDING_NONE,
            interest_cap_annual_rate=_num(cap_rate_raw) if cap_rate_raw not in (None, "") else None,
            interest_cap_day_basis=cap_basis,
            fixed_penalty=_num(data.get("fixed_penalty", "0")),
            continuous_penalty=_num(data.get("continuous_penalty", "0")),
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
    note: str = ""
    # ---- 历史任务复制留痕（新复制出来的案件才填写，原案件不受影响）----
    copied_from_task_id: str = ""
    copied_at: str = ""
    copied_from_version: str = ""
    updated_at: str = ""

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
            "note": self.note,
            "copied_from_task_id": self.copied_from_task_id,
            "copied_at": self.copied_at,
            "copied_from_version": self.copied_from_version,
            "updated_at": self.updated_at,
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
            note=data.get("note", ""),
            copied_from_task_id=data.get("copied_from_task_id", ""),
            copied_at=data.get("copied_at", ""),
            copied_from_version=data.get("copied_from_version", ""),
            updated_at=data.get("updated_at", ""),
        )

    def resolved_expiry_date(self) -> date | None:
        """优先使用直接录入的届满日；否则由生效日 + 履行天数推算。"""
        if self.expiry_date:
            return self.expiry_date
        if self.effective_date:
            from .calendar_utils import expiry_deadline

            return expiry_deadline(self.effective_date, self.perform_days)
        return None
