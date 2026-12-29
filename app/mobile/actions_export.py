"""导出文件的落盘、系统分享与另存。

安卓端优先把文件写入公共「下载 / ExecFund」目录（MediaStore，无需存储权限），
再用系统分享 Intent 发送；桌面环境回退到用户主目录，便于本地预览。
"""

from __future__ import annotations

from pathlib import Path

from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.scrollview import ScrollView

from . import file_picker
from .ui_base import AppPopup as Popup, GhostButton, InfoRow


class ExportMixin:
    """导出与分享（由 ExecFundApp 组装）。"""

    def export_dir(self) -> Path:
        base = None
        try:
            from jnius import autoclass  # type: ignore

            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            base = activity.getExternalFilesDir(None).getAbsolutePath()
        except Exception:
            base = None
        if not base:
            base = str(Path.home() / "ExecFundExports")
        path = Path(base) / "执行款分配输出"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _publish_to_android_downloads(self, paths: dict[str, Path]) -> dict[str, object]:
        """Android 10+ 通过 MediaStore.Downloads 写入公共下载目录，无需存储权限。"""
        uris: dict[str, object] = {}
        try:
            from jnius import autoclass  # type: ignore

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            ContentValues = autoclass("android.content.ContentValues")
            MediaStoreDownloads = autoclass("android.provider.MediaStore$Downloads")
            MediaColumns = autoclass("android.provider.MediaStore$MediaColumns")
            Environment = autoclass("android.os.Environment")

            activity = PythonActivity.mActivity
            resolver = activity.getContentResolver()
            mime_map = {
                "pdf": "application/pdf",
                "excel": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "word": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "minutes": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            }
            for key, file_path in paths.items():
                values = ContentValues()
                values.put(MediaColumns.DISPLAY_NAME, file_path.name)
                values.put(MediaColumns.MIME_TYPE, mime_map.get(key, "application/octet-stream"))
                values.put(MediaColumns.RELATIVE_PATH, f"{Environment.DIRECTORY_DOWNLOADS}/ExecFund")
                uri = resolver.insert(MediaStoreDownloads.EXTERNAL_CONTENT_URI, values)
                if uri is not None:
                    out_stream = resolver.openOutputStream(uri)
                    out_stream.write(file_path.read_bytes())
                    out_stream.close()
                    uris[key] = uri
        except Exception:
            return {}
        return uris

    def share_last_export(self) -> None:
        paths = getattr(self, "_last_export_paths", {})
        if not paths:
            self.toast("请先生成材料再分享")
            return
        uris = getattr(self, "_last_export_uris", {}) or {}
        uri = uris.get("pdf") or next(iter(uris.values()), None)
        target = paths.get("pdf") or next(iter(paths.values()))
        try:
            from jnius import autoclass  # type: ignore

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")
            activity = PythonActivity.mActivity
            if uri is None:
                self.toast(f"未生成系统共享 URI，文件位于：{target.parent}")
                return
            intent = Intent(Intent.ACTION_SEND)
            intent.setType("*/*")
            intent.putExtra(Intent.EXTRA_STREAM, uri)
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            activity.startActivity(Intent.createChooser(intent, "分享执行款分配材料"))
        except Exception:
            self.toast(f"当前环境不支持系统分享，文件保存在：{target.parent}")

    def save_exports_to_folder(self) -> None:
        paths = getattr(self, "_last_export_paths", {})
        if not paths:
            self.toast("请先生成材料")
            return
        btn_h = max(dp(44), self.btn_sm_h)
        btn_w = dp(86) if self.elder_mode else dp(72)
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)
        grid = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
        grid.bind(minimum_height=grid.setter("height"))
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(grid)
        box.add_widget(scroll)
        close = GhostButton(text="关闭", height=btn_h)
        box.add_widget(close)
        popup = Popup(title="另存到手机其他目录", content=box, size_hint=(0.95, 0.84), title_size=self.fs_title)
        for key, path in paths.items():
            info = InfoRow(text=f"{self._export_key_label(key)}\n{path.name}")
            row = BoxLayout(size_hint_y=None, height=max(dp(56), btn_h), spacing=self.gap_sm)
            info.bind(height=lambda _w, h, r=row, bh=btn_h: setattr(r, "height", max(dp(56), bh, h)))
            row.add_widget(info)
            btn = GhostButton(text="另存", size_hint_x=None, width=btn_w, height=btn_h)
            btn.bind(on_release=lambda _b, src=path, name=path.name: self._choose_save_target(name, src))
            row.add_widget(btn)
            grid.add_widget(row)
        close.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def _choose_save_target(self, name: str, source: Path) -> None:
        def _done(target: str) -> None:
            self.toast(f"已另存：{target}")

        def _fail(message: str) -> None:
            self.toast(message)

        file_picker.choose_save_file(name, source, _done, _fail)
