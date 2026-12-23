"""日期与计息天数工具。

计息区间统一采用"左闭右开"的内部表示 [start, end)：
- 计息天数 = (end - start).days
- 外部传入的"截止日"会被转换为 end = 截止日 + 1 天，
  从而"自起算日至截止日止"的每一天都被计入，且不重复。

这样处理的理由：
- 判决通常表述为"自 X 日起至实际清偿之日止"，首尾两日均应计入；
- 内部半开区间保证相邻区间拼接后不重不漏，便于逐段复核。
"""

from __future__ import annotations

from datetime import date, timedelta


def parse_date(value: str | date | None) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip().replace("/", "-").replace(".", "-")
    parts = text.split("-")
    if len(parts) != 3:
        raise ValueError(f"无法解析日期：{value}")
    return date(int(parts[0]), int(parts[1]), int(parts[2]))


def d2s(value: date | None) -> str:
    return value.isoformat() if value else ""


def inclusive_days(start: date, end: date) -> int:
    """闭区间天数（含首尾），用于外部核对与展示。"""
    if end < start:
        return 0
    return (end - start).days + 1


def half_open_end(cutoff: date) -> date:
    """把"至截止日止"转换为内部半开区间的右端点。"""
    return cutoff + timedelta(days=1)


def add_days(value: date, days: int) -> date:
    return value + timedelta(days=days)


def next_day(value: date) -> date:
    return value + timedelta(days=1)


def max_date(a: date | None, b: date | None) -> date | None:
    if a is None:
        return b
    if b is None:
        return a
    return a if a >= b else b


def min_date(a: date | None, b: date | None) -> date | None:
    if a is None:
        return b
    if b is None:
        return a
    return a if a <= b else b


def expiry_deadline(effective_date: date, perform_days: int) -> date:
    """根据"生效之日起 N 日内履行"计算履行期限届满日。

    采用自然日口径（判决主文常见的"十日内"通常按自然日计算，
    如法院另有说明应在界面上直接录入届满日）。
    """
    return effective_date + timedelta(days=max(perform_days, 0))
