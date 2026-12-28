"""金额计算基础工具。

设计约束（对应任务书"金额计算：Decimal"）：
- 全程使用 Decimal，禁止 float 参与任何金额运算。
- 统一舍入为"分"（0.01），ROUND_HALF_UP（四舍五入），与司法实务通行做法一致。
- 计算精度 34 位有效数字；区间利息累加时不舍入，仅在实际清偿（金额大于 0）和截止日舍入到分，尾差并入该结算点前最后一个产生利息的区间。
"""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, getcontext
from typing import Iterable

CENT = Decimal("0.01")
ZERO = Decimal("0")

# 提高全局精度，保证分段计息、乘除运算不丢精度
getcontext().prec = 34

_FLOAT_ERR = "金额禁止使用 float，请传入 str / int / Decimal"


def D(value: object) -> Decimal:
    """把输入安全地转换为 Decimal。

    float 一律拒绝：二进制浮点会产生 0.1 + 0.2 != 0.3 之类误差，
    在司法金额场景中不可接受。
    """
    if isinstance(value, Decimal):
        return value
    if value is None or value == "":
        return ZERO
    if isinstance(value, bool):
        raise TypeError(_FLOAT_ERR)
    if isinstance(value, float):
        raise TypeError(_FLOAT_ERR)
    if isinstance(value, int):
        return Decimal(value)
    return Decimal(str(value).strip().replace(",", "").replace("，", ""))


def q2(value: object) -> Decimal:
    """四舍五入到分。"""
    return D(value).quantize(CENT, rounding=ROUND_HALF_UP)


def q2_down(value: object) -> Decimal:
    """向下截断到分（用于比例分配先截断、再补尾差）。"""
    return D(value).quantize(CENT, rounding=ROUND_DOWN)


def is_negative(value: object) -> bool:
    return D(value) < ZERO


def fmt(value: object) -> str:
    """格式化为千分位字符串，保留两位小数。"""
    v = q2(value)
    sign = "-" if v < 0 else ""
    body = f"{abs(v):,.2f}"
    return sign + body


def fmt_plain(value: object) -> str:
    """不带千分位，用于写入数据库或文件字段。"""
    return f"{q2(value):.2f}"


def fmt_rate(value: object, digits: int = 4) -> str:
    """格式化利率，保留指定小数位（默认 4 位）。"""
    v = D(value)
    quant = Decimal(1).scaleb(-digits)
    return f"{v.quantize(quant, rounding=ROUND_HALF_UP):f}"


def sum_all(values: Iterable[object]) -> Decimal:
    total = ZERO
    for v in values:
        total += D(v)
    return total


def allocate_remainder(total: Decimal, parts: list[Decimal]) -> list[Decimal]:
    """把 total 与各 parts 之和的差额补足到 parts 上（补尾差）。

    规则：差额逐分补到绝对值最大的部分，若相同则按索引先后。
    调用方需保证 parts 之和 <= total。
    """
    diff = q2(D(total) - sum_all(parts))
    if diff == ZERO:
        return list(parts)
    result = list(parts)
    step = CENT if diff > 0 else -CENT
    remaining_steps = int(abs(diff) / CENT)
    order = sorted(range(len(result)), key=lambda i: (-abs(result[i]), i))
    if not order:
        return result
    idx = 0
    for _ in range(remaining_steps):
        result[order[idx % len(order)]] += step
        idx += 1
    return result
