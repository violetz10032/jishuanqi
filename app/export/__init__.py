"""导出子包：Excel / Word / 快照 / PDF。

安卓精简包不内置 reportlab（其配方下载源对 CI 不可用），因此 PDF 导出改为可选：
缺少 reportlab 时 `export_pdf` 为 None，调用方（app/service.py）会自动跳过 PDF，
不影响 Word / Excel / 快照等其余能力。
"""

from .excel_export import export_excel
from .snapshot import build_snapshot, compute_payload_hash, from_json, to_json
from .word_export import export_word

__all__ = [
    "export_excel",
    "export_word",
    "build_snapshot",
    "compute_payload_hash",
    "to_json",
    "from_json",
]

try:  # 桌面端有 reportlab；安卓精简包没有
    from .pdf_export import export_pdf
except ImportError:  # pragma: no cover - 仅在缺少 reportlab 的环境触发
    export_pdf = None  # type: ignore[assignment]
else:
    __all__.append("export_pdf")
