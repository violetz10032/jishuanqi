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


_CN_DIGITS = "〇一二三四五六七八九"


def cn_date(value: date | None) -> str:
    """把日期转为公文落款的中文表述，如 2026-11-30 → 二〇二六年十一月三十日。"""
    if value is None:
        return ""
    year = "".join(_CN_DIGITS[int(ch)] for ch in str(value.year))
    return f"{year}年{cn_month_day(value.month, value.day)}"


def cn_month_day(month: int, day: int) -> str:
    return f"{_cn_number(month)}月{_cn_number(day)}日"


def _cn_number(value: int) -> str:
    """1 → 一，10 → 十，15 → 十五，20 → 二十，30 → 三十。"""
    if value <= 10:
        return "十" if value == 10 else _CN_DIGITS[value]
    if value < 20:
        return "十" + _CN_DIGITS[value - 10]
    tens, ones = divmod(value, 10)
    return _CN_DIGITS[tens] + "十" + (_CN_DIGITS[ones] if ones else "")
