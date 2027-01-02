"""导出前清洗文本：Word / Excel 的 XML 不接受控制字符（常见于从 PDF、网页粘贴的姓名和案号）。"""

from __future__ import annotations

import re
from typing import Any

_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def clean_text(value: Any) -> str:
    return _ILLEGAL.sub("", str(value))
