"""LPR（贷款市场报价利率）参数表与利率解析。

说明：
- LPR 由全国银行间同业拆借中心每月 20 日（遇节假日顺延）公布。
- 本程序完全离线运行，因此 LPR 数值只能来自本地参数表，由使用人核对后维护。
- 随程序附带的 lpr_seed.json 仅为方便录入的初始数据，**不构成权威数据源**，
  正式使用前必须与官方网站公布值逐条核对（界面会持续提示该事项）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterable

from .money import D


@dataclass(frozen=True)
class LprEntry:
    effective_date: date
    one_year: Decimal
    five_year: Decimal | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "effective_date": self.effective_date.isoformat(),
            "one_year": str(self.one_year),
            "five_year": str(self.five_year) if self.five_year is not None else None,
        }


class LprTable:
    """按生效日落地的 LPR 表。查询规则：取生效日 <= 目标日的最近一条。"""

    def __init__(self, entries: Iterable[LprEntry] = ()) -> None:
        self._entries = sorted(entries, key=lambda e: e.effective_date)

    def __len__(self) -> int:
        return len(self._entries)

    def add(self, entry: LprEntry) -> None:
        self._entries = sorted([*self._entries, entry], key=lambda e: e.effective_date)

    @property
    def entries(self) -> list[LprEntry]:
        return list(self._entries)

    def rate_on(self, day: date, term: str = "1y") -> Decimal | None:
        found: Decimal | None = None
        for entry in self._entries:
            if entry.effective_date <= day:
                found = entry.one_year if term == "1y" else entry.five_year
            else:
                break
        return found

    def change_dates(self, start: date, end: date) -> list[date]:
        return [e.effective_date for e in self._entries if start <= e.effective_date <= end]

    @classmethod
    def from_json_file(cls, path: str | Path) -> "LprTable":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_list(data)

    @classmethod
    def from_list(cls, data: list[dict]) -> "LprTable":
        return cls(
            LprEntry(
                effective_date=date.fromisoformat(item["effective_date"]),
                one_year=D(item["one_year"]),
                five_year=D(item["five_year"]) if item.get("five_year") else None,
            )
            for item in data
        )

    def to_list(self) -> list[dict]:
        return [e.to_dict() for e in self._entries]

    def to_json_file(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps(self.to_list(), ensure_ascii=False, indent=2), encoding="utf-8"
        )


def detect_segment_overlaps(segments: list) -> bool:
    """检查是否存在两个均显式填写了截止日的利率分段发生区间重叠。"""
    ordered = sorted(segments, key=lambda s: (s.start, s.end or date.max))
    for i, a in enumerate(ordered):
        if a.end is None:
            continue
        for b in ordered[i + 1 :]:
            if b.start <= a.end:
                return True
    return False


def resolve_annual_rate(
    segments: list, day: date, lpr: LprTable
) -> tuple[Decimal | None, object | None]:
    """求某一天适用的年利率。

    当某一段未填截止日（延续至下一分段）导致多段同时覆盖当日时，
    取起始日最晚（最新生效）的分段。
    返回 (年利率, 命中的分段)。未命中分段时返回 (None, None)。
    """
    matched = [s for s in segments if s.contains(day)]
    if not matched:
        return None, None
    seg = sorted(matched, key=lambda s: s.start)[-1]
    term = getattr(seg, "lpr_term", "1y") or "1y"
    if seg.mode == "fixed":
        return seg.annual_rate, seg
    if seg.mode == "lpr_multiple":
        base = lpr.rate_on(day, term=term)
        if base is None:
            return None, seg
        return base * seg.lpr_multiple, seg
    if seg.mode == "lpr_plus":
        base = lpr.rate_on(day, term=term)
        if base is None:
            return None, seg
        return base + seg.lpr_plus, seg
    return None, seg
