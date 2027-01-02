"""最近一次可撤销操作管理（纯 Python，不依赖 Kivy）。

设计目标：
- 为删除案件、删除债权、移出本次案件、删除利率分段、删除标的物/资金来源/责任关系、
  删除历史任务、删除 LPR 记录、清空筛选等操作提供统一的「撤销最近一次操作」能力；
- 不改变核心存储结构与计算逻辑，撤销闭包通过既有 controller/repo 接口安全恢复快照。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass
class UndoEntry:
    """单条可撤销操作记录。"""

    label: str
    undo_fn: Callable[[], None]
    detail: str = ""


class UndoManager:
    """有界撤销栈（默认保留最近 10 步可撤销操作）。"""

    def __init__(self, max_size: int = 10) -> None:
        self._max_size = max(1, int(max_size))
        self._stack: list[UndoEntry] = []

    @property
    def can_undo(self) -> bool:
        return bool(self._stack)

    @property
    def last_label(self) -> str:
        return self._stack[-1].label if self._stack else ""

    @property
    def last_detail(self) -> str:
        return self._stack[-1].detail if self._stack else ""

    @property
    def count(self) -> int:
        return len(self._stack)

    def record(self, label: str, undo_fn: Callable[[], None], detail: str = "") -> None:
        """记录一条新的可撤销操作。"""
        clean_label = (label or "最近一次操作").strip()
        self._stack.append(UndoEntry(label=clean_label, undo_fn=undo_fn, detail=(detail or "").strip()))
        if len(self._stack) > self._max_size:
            self._stack = self._stack[-self._max_size :]

    def undo(self) -> tuple[bool, str]:
        """执行最近一次可撤销操作，返回 (是否成功, 提示信息)。"""
        if not self._stack:
            return False, "当前没有可撤销的操作"
        entry = self._stack.pop()
        try:
            entry.undo_fn()
        except Exception as exc:
            return False, f"撤销「{entry.label}」失败：{exc}"
        return True, f"已撤销：{entry.label}"

    def clear(self) -> None:
        """清空撤销栈（例如锁屏/切换数据库时）。"""
        self._stack.clear()
