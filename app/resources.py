"""资源路径解析（兼容源码运行与 PyInstaller 打包后的单文件/单目录模式）。"""

from __future__ import annotations

import sys
from pathlib import Path


def base_dir() -> Path:
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        return Path(bundled)
    return Path(__file__).resolve().parent.parent


def resource_path(relative: str) -> Path:
    return base_dir() / relative


def rules_path() -> Path:
    return resource_path("app/rules/rules.json")


def lpr_seed_path() -> Path:
    return resource_path("app/rules/lpr_seed.json")
