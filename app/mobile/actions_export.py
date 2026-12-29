"""导出文件的应用内离线预览、外部应用打开（WPS 等）、系统分享与另存。

设计要点：
- Android 10+ 通过 MediaStore.Downloads 写入公共「下载 / ExecFund」目录（无需额外存储权限），
  使用 IS_PENDING 事务写入，并在同名重复导出前清理旧记录，避免反复导出堆积副本或返回失效 URI；
- 外部打开使用 Intent.ACTION_VIEW + 精确 MIME + FLAG_GRANT_READ_URI_PERMISSION + FLAG_ACTIVITY_NEW_TASK，
  确保手机端可直接调起 WPS Office 等软件打开原文件；
- 应用内离线预览直接从同一核算快照（Word/PDF）或已生成 Excel 工作簿读取并分页/分段渲染，
  无需退出应用寻找文件，且完全离线运行。
"""

from __future__ import annotations

from pathlib import Path

from kivy.clock import Clock
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView

from ..export.plan_content import (
    build_minutes_blocks,
    build_plan_blocks,
    build_receipt_blocks,
    render_blocks_preview_text,
)
from . import file_picker
from .ui_base import AppPopup as Popup, ChoicePill, GhostButton, InfoRow, PrimaryButton

EXPORT_MIME_TYPES: dict[str, str] = {
    "word": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "receipt": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "minutes": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "excel": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}


def export_mime_type(key: str, path: Path | None = None) -> str:
    """按导出类型或扩展名返回精确 MIME 类型，避免 Android 无法匹配 WPS 等办公应用。"""
    if key in EXPORT_MIME_TYPES:
        return EXPORT_MIME_TYPES[key]
    suffix = (path.suffix.lower() if path is not None else "")
    if suffix == ".docx":
        return EXPORT_MIME_TYPES["word"]
    if suffix == ".xlsx":
        return EXPORT_MIME_TYPES["excel"]
    if suffix == ".pdf":
        return EXPORT_MIME_TYPES["pdf"]
    return "application/octet-stream"


def format_file_size(path: Path) -> str:
    try:
        size = path.stat().st_size
    except OSError:
        return "未知大小"
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.2f} MB"


def read_excel_preview_sheets(path: Path, *, max_rows: int = 80) -> list[tuple[str, list[str]]]:
    """离线读取已生成 Excel 工作簿各工作表用于应用内预览。"""
    from openpyxl import load_workbook

    wb = load_workbook(str(path), data_only=True, read_only=True)
    result: list[tuple[str, list[str]]] = []
    try:
        for name in wb.sheetnames:
            ws = wb[name]
            lines: list[str] = []
            for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                if idx > max_rows:
                    lines.append(f"……（仅预览前 {max_rows} 行，完整表格请点「用应用打开」或「另存」）")
                    break
                if not any(v is not None and str(v).strip() != "" for v in row):
                    continue
                formatted: list[str] = []
                for v in row:
                    if v is None:
                        continue
                    if isinstance(v, float):
                        formatted.append(f"{v:,.2f}")
                    else:
                        formatted.append(str(v).strip())
                if formatted:
                    lines.append(" ｜ ".join(formatted))
            result.append((name, lines or ["（空工作表）"]))
    finally:
        wb.close()
    return result


class ExportMixin:
    """导出文件管理、应用内离线预览、打开、分享与另存（由 ExecFundApp 组装）。"""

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
        """Android 10+ 通过 MediaStore.Downloads 写入公共下载目录，使用 IS_PENDING 保证完整落盘并清理同名旧项。"""
        uris: dict[str, object] = {}
        self._last_publish_errors: dict[str, str] = {}
        try:
            from jnius import autoclass  # type: ignore

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            ContentValues = autoclass("android.content.ContentValues")
            MediaStoreDownloads = autoclass("android.provider.MediaStore$Downloads")
            MediaColumns = autoclass("android.provider.MediaStore$MediaColumns")
            Environment = autoclass("android.os.Environment")

            activity = PythonActivity.mActivity
            resolver = activity.getContentResolver()
            rel_dir = f"{Environment.DIRECTORY_DOWNLOADS}/ExecFund"
            for key, file_path in paths.items():
                if not file_path.is_file():
                    self._last_publish_errors[key] = "本地文件不存在"
                    continue
                mime = export_mime_type(key, file_path)
                # 清理本应用先前导出的同名记录，避免重复导出产生 (1)/(2) 副本或打开旧文件
                try:
                    resolver.delete(
                        MediaStoreDownloads.EXTERNAL_CONTENT_URI,
                        f"{MediaColumns.DISPLAY_NAME}=? AND {MediaColumns.RELATIVE_PATH} LIKE ?",
                        [file_path.name, "%ExecFund%"],
                    )
                except Exception:
                    pass
                values = ContentValues()
                values.put(MediaColumns.DISPLAY_NAME, file_path.name)
                values.put(MediaColumns.MIME_TYPE, mime)
                values.put(MediaColumns.RELATIVE_PATH, rel_dir)
                try:
                    values.put(MediaColumns.IS_PENDING, 1)
                    used_pending = True
                except Exception:
                    used_pending = False
                uri = resolver.insert(MediaStoreDownloads.EXTERNAL_CONTENT_URI, values)
                if uri is None:
                    self._last_publish_errors[key] = "系统未能创建下载目录文件句柄"
                    continue
                try:
                    out_stream = resolver.openOutputStream(uri, "w")
                    if out_stream is None:
                        raise OSError("系统未返回可写输出流")
                    try:
                        out_stream.write(file_path.read_bytes())
                        out_stream.flush()
                    finally:
                        out_stream.close()
                    if used_pending:
                        done_vals = ContentValues()
                        done_vals.put(MediaColumns.IS_PENDING, 0)
                        resolver.update(uri, done_vals, None, None)
                    uris[key] = uri
                except Exception as exc:
                    try:
                        resolver.delete(uri, None, None)
                    except Exception:
                        pass
                    self._last_publish_errors[key] = str(exc)
        except Exception:
            return {}
        return uris

    def _ensure_android_uri(self, key: str, path: Path):
        uris = getattr(self, "_last_export_uris", None) or {}
        uri = uris.get(key)
        if uri is not None:
            return uri
        published = self._publish_to_android_downloads({key: path})
        if published.get(key) is not None:
            uris = dict(uris)
            uris[key] = published[key]
            self._last_export_uris = uris
            return uris[key]
        return None

    def _export_file_entry(self, key: str) -> Path | None:
        paths = getattr(self, "_last_export_paths", None) or {}
        path = paths.get(key)
        if path is None or not Path(path).is_file():
            self.toast("该文件尚未生成或已被移除，请重新点击「生成分配材料」")
            return None
        return Path(path)

    def _preview_snapshot_for_export(self) -> dict | None:
        snap = getattr(self, "_last_export_snapshot", None)
        if snap:
            return snap
        if self.controller is not None and self.controller.workflow is not None:
            return self.controller.workflow.snapshot
        return None

    def preview_export_file(self, key: str):
        """应用内离线预览：Word / 送达确认书 / 评议笔录 / PDF 展示结构化文书，Excel 支持切换工作表浏览。"""
        path = self._export_file_entry(key)
        if path is None:
            return None
        self._dismiss_open_popups()
        label = self._export_key_label(key)
        is_excel = key == "excel" or path.suffix.lower() == ".xlsx"

        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)
        meta_lbl = Label(
            text=f"{path.name}\n大小：{format_file_size(path)} · 离线应用内预览（与导出原文件同源）",
            font_name=self.font_name,
            font_size=self.fs_hint,
            color=self.c_muted,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        meta_lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(120)), None)))
        meta_lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(22), ts[1] + dp(4))))
        box.add_widget(meta_lbl)

        sv = ScrollView(do_scroll_x=False, bar_width=dp(4), scroll_type=["bars", "content"])
        body_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(4), padding=[dp(2), dp(4), dp(6), dp(8)])
        body_box.bind(minimum_height=body_box.setter("height"))
        sv.add_widget(body_box)

        def _render_lines(lines: list[str]) -> None:
            body_box.clear_widgets()
            avail = max(sv.width - dp(14), dp(180))
            for raw in lines:
                line = str(raw)
                is_head = line.startswith(("【", "《", "一、", "二、", "三、", "四、", "五、", "六、", "七、", "══"))
                is_warn = line.startswith(("!!!", "※"))
                lbl = Label(
                    text=line if line.strip() else " ",
                    font_name=self.font_name,
                    font_size=self.fs_label if is_head else self.fs_body,
                    bold=is_head or is_warn,
                    color=self.c_danger if is_warn else (self.a_main if is_head else self.c_text),
                    size_hint_y=None,
                    halign="left",
                    valign="top",
                    text_size=(avail, None),
                )
                lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(6), dp(100)), None)))
                lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(18), ts[1] + dp(4))))
                body_box.add_widget(lbl)
            sv.scroll_y = 1.0

        def _sync_widths(*_args) -> None:
            avail = max(sv.width - dp(14), dp(120))
            for child in body_box.children:
                if isinstance(child, Label):
                    child.text_size = (avail, None)
                    child.texture_update()
                    child.height = max(dp(18), child.texture_size[1] + dp(4))

        if is_excel:
            try:
                sheets = read_excel_preview_sheets(path)
            except Exception as exc:
                self.toast(f"预览 Excel 失败：{exc}")
                return None
            tab_sv = ScrollView(do_scroll_y=False, do_scroll_x=True, size_hint_y=None, height=max(dp(44), self.pill_h + dp(4)))
            tab_row = BoxLayout(orientation="horizontal", size_hint_x=None, spacing=dp(6))
            tab_row.bind(minimum_width=tab_row.setter("width"))
            tab_sv.add_widget(tab_row)
            box.add_widget(tab_sv)
            pills: list[tuple[str, ChoicePill, list[str]]] = []

            def _select_sheet(target_name: str) -> None:
                for sname, pill, lines in pills:
                    pill.active = sname == target_name
                    if sname == target_name:
                        _render_lines(lines)
                Clock.schedule_once(_sync_widths, 0)

            for idx, (sname, lines) in enumerate(sheets):
                pill = ChoicePill(
                    text=sname,
                    active=(idx == 0),
                    size_hint_x=None,
                    width=max(dp(96), dp(len(sname) * 16 + 24)),
                    height=max(dp(40), self.pill_h),
                )
                pill.bind(on_release=lambda _b, n=sname: _select_sheet(n))
                tab_row.add_widget(pill)
                pills.append((sname, pill, lines))
            if sheets:
                _render_lines(sheets[0][1])
        else:
            snap = self._preview_snapshot_for_export()
            if snap is None:
                _render_lines(["未找到对应核算快照，请使用「用应用打开」查看原文件。"])
            else:
                debtor = (
                    (self.controller.task.debtor if self.controller and self.controller.task else "")
                    or ""
                )
                court = (snap.get("meta") or {}).get("court", "")
                if key == "receipt":
                    blocks = build_receipt_blocks(snap, court=court, debtor=debtor)
                elif key == "minutes":
                    blocks = build_minutes_blocks(snap, court=court, debtor=debtor)
                else:
                    blocks = build_plan_blocks(snap, court=court, debtor=debtor, audience="party")
                text = render_blocks_preview_text(blocks)
                _render_lines(text.splitlines())

        box.add_widget(sv)
        btn_h = max(dp(44), self.btn_sm_h)
        foot = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        open_btn = PrimaryButton(text="WPS/应用打开", height=btn_h)
        share_btn = GhostButton(text="分享", height=btn_h)
        close_btn = GhostButton(text="关闭", height=btn_h)
        foot.add_widget(open_btn)
        foot.add_widget(share_btn)
        foot.add_widget(close_btn)
        box.add_widget(foot)

        popup = Popup(title=f"离线预览 · {label}", content=box, size_hint=(0.96, 0.92), title_size=self.fs_title)
        sv.bind(width=_sync_widths)
        popup.bind(on_open=lambda *_: Clock.schedule_once(_sync_widths, 0))
        popup.bind(on_dismiss=self._schedule_redraw)
        open_btn.bind(on_release=lambda *_: (popup.dismiss(), self.open_export_file(key)))
        share_btn.bind(on_release=lambda *_: (popup.dismiss(), self.share_export_file(key)))
        close_btn.bind(on_release=lambda *_: popup.dismiss())
        popup.open()
        return popup

    def open_export_file(self, key: str) -> None:
        """调用系统已安装的 WPS Office / PDF 阅读器打开单个原文件（带精确 MIME 与临时读权限）。"""
        path = self._export_file_entry(key)
        if path is None:
            return
        mime = export_mime_type(key, path)
        try:
            from jnius import autoclass  # type: ignore

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")
            activity = PythonActivity.mActivity
            uri = self._ensure_android_uri(key, path)
            if uri is None:
                self.toast(f"未能获取系统文件 URI，可点「另存」保存后用 WPS 打开（原目录：{path.parent}）")
                return
            intent = Intent(Intent.ACTION_VIEW)
            intent.setDataAndType(uri, mime)
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK)
            chooser = Intent.createChooser(intent, f"选择应用打开（推荐 WPS）：{path.name}")
            chooser.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            activity.startActivity(chooser)
        except Exception as exc:
            err_name = type(exc).__name__
            if "ActivityNotFound" in err_name or "ActivityNotFound" in str(exc):
                self.toast("未找到可打开此类文件的应用（建议安装 WPS Office），可先使用「应用内预览」或「另存」")
            else:
                self.toast(f"当前环境不支持调用外部应用打开，请使用「应用内预览」；文件位于：{path}")

    def share_export_file(self, key: str) -> None:
        """分享单个已生成文件（精确 MIME + FLAG_GRANT_READ_URI_PERMISSION）。"""
        path = self._export_file_entry(key)
        if path is None:
            return
        mime = export_mime_type(key, path)
        try:
            from jnius import autoclass  # type: ignore

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")
            activity = PythonActivity.mActivity
            uri = self._ensure_android_uri(key, path)
            if uri is None:
                self.toast(f"未生成系统共享 URI，可点「另存」保存；文件位于：{path.parent}")
                return
            intent = Intent(Intent.ACTION_SEND)
            intent.setType(mime)
            intent.putExtra(Intent.EXTRA_STREAM, uri)
            intent.putExtra(Intent.EXTRA_SUBJECT, path.name)
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK)
            chooser = Intent.createChooser(intent, f"分享：{path.name}")
            chooser.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            activity.startActivity(chooser)
        except Exception:
            self.toast(f"当前环境不支持系统分享，文件保存在：{path}")

    def save_export_file(self, key: str) -> None:
        """将单个已生成文件通过系统文件选择器（SAF）另存到手机任意目录。"""
        path = self._export_file_entry(key)
        if path is None:
            return
        self._choose_save_target(path.name, path)

    def share_last_export(self) -> None:
        paths = getattr(self, "_last_export_paths", {})
        if not paths:
            self.toast("请先生成材料再分享")
            return
        preferred = "word" if "word" in paths else next(iter(paths.keys()))
        self.share_export_file(preferred)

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
        popup.bind(on_dismiss=self._schedule_redraw)
        popup.open()

    def _choose_save_target(self, name: str, source: Path) -> None:
        def _done(target: str) -> None:
            self.toast(f"已另存：{target}")

        def _fail(message: str) -> None:
            self.toast(message)

        file_picker.choose_save_file(name, source, _done, _fail)

