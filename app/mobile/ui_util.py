"""手机端界面层的小工具：日期与金额解析。

金额一律转 Decimal，避免二进制浮点误差；日期只接受 YYYY-MM-DD（也兼容 / 与 .）。
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from ..core.money import fmt


def parse_date(text: str, field: str = "日期") -> date | None:
    raw = (text or "").strip().replace("/", "-").replace(".", "-")
    if not raw:
        return None
    parts = raw.split("-")
    if len(parts) != 3:
        raise ValueError(f"{field}格式应为 YYYY-MM-DD")
    try:
        return date(int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError as exc:
        raise ValueError(f"{field}不是有效日期：{text}") from exc


def date_picker_shortcuts(today: date | None = None) -> dict[str, date]:
    """日历快捷选择项：今天、昨天、本月首日、本月末日（不改变任何计息天数与首尾日口径）。"""
    base = today or date.today()
    last_day = calendar.monthrange(base.year, base.month)[1]
    return {
        "今天": base,
        "昨天": base - timedelta(days=1),
        "本月首日": base.replace(day=1),
        "本月末日": base.replace(day=last_day),
    }


def parse_money(text: str, field: str = "金额") -> Decimal:
    raw = (text or "").strip().replace(",", "").replace("，", "")
    if not raw:
        return Decimal("0")
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"{field}不是有效数字") from exc
    if value < 0:
        raise ValueError(f"{field}不能为负数")
    return value


def format_money(value) -> str:
    try:
        return fmt(Decimal(str(value or "0")))
    except Exception:
        return "0.00"

