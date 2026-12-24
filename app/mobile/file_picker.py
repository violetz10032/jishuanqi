"""备份文件的外部导入 / 导出选择器。

安卓端用系统文件选择器（SAF）：用户可以把 .mbak 放在微信/网盘任意目录后导入，
也可以把备份导出到「下载」等公共目录，换机时拷走。
桌面或没有 SAF 的环境（含自动化测试）回退到 Kivy 自带的文件选择框。

安卓分支依赖 python-for-android 的 android.activity 与 jnius，无法在本机
（无 Android 运行时）验证，因此所有异常都会回调 on_error，界面据此提示，
不会让应用崩溃。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Callable

REQUEST_OPEN = 0xE01
REQUEST_SAVE = 0xE02


def is_android() -> bool:
    """是否为 python-for-android 运行环境（而非桌面预览）。"""
    return bool(os.environ.get("ANDROID_ARGUMENT") or os.environ.get("P4A_BOOTSTRAP"))


def _temp_copy_name(name: str) -> Path:
    from tempfile import gettempdir

    safe = Path(name or "backup.mbak").name.replace("/", "_").replace("\\", "_")
    return Path(gettempdir()) / f"execfund-import-{safe}"


def choose_open_file(
    on_ready: Callable[[Path], None],
    on_error: Callable[[str], None],
    accept: str = ".mbak",
) -> None:
    """让用户选择一个备份文件；安卓返回临时副本路径，桌面直接返回所选路径。"""
    if is_android():
        _android_open(on_ready, on_error, accept)
        return
    _desktop_open(on_ready, on_error, accept)


def choose_save_file(
    default_name: str,
    source: Path,
    on_done: Callable[[str], None],
    on_error: Callable[[str], None],
) -> None:
    """把已生成的备份另存到用户指定位置（安卓走 SAF，桌面选目录后复制）。"""
    if is_android():
        _android_save(default_name, source, on_done, on_error)
        return
    _desktop_save(default_name, source, on_done, on_error)


# ---------------------------------------------------------------- 安卓 SAF


def _android_read_bytes(uri) -> bytes:
    from jnius import autoclass  # type: ignore

    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    ByteArrayOutputStream = autoclass("java.io.ByteArrayOutputStream")
    resolver = PythonActivity.mActivity.getContentResolver()
    stream = resolver.openInputStream(uri)
    if stream is None:
        raise OSError("系统没有返回可读文件流（可能是不支持的内容来源）")
    out = ByteArrayOutputStream()
    buffer = bytearray(64 * 1024)
    try:
        while True:
            count = stream.read(buffer)
            if count is None or count <= 0:
                break
            out.write(buffer, 0, count)
    finally:
        stream.close()
    return bytes(out.toByteArray())


def _android_write_bytes(uri, data: bytes) -> None:
    from jnius import autoclass  # type: ignore

    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    resolver = PythonActivity.mActivity.getContentResolver()
    stream = resolver.openOutputStream(uri)
    if stream is None:
        raise OSError("系统没有返回可写文件流")
    try:
        stream.write(data)
        stream.flush()
    finally:
        stream.close()


def _android_open(on_ready, on_error, accept: str) -> None:
    try:
        from android import activity  # type: ignore
        from jnius import autoclass  # type: ignore

        Intent = autoclass("android.content.Intent")
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
        intent.addCategory(Intent.CATEGORY_OPENABLE)
        # 用 */* 让各机型都能看到 .mbak（它不是标准 MIME 类型），扩展名在回调里校验
        intent.setType("*/*")
    except Exception as exc:  # pragma: no cover - 仅安卓运行时进入
        on_error(f"当前环境不支持系统文件选择：{exc}")
        return

    def _on_result(request_code, result_code, data):  # pragma: no cover - 需真机
        if request_code != REQUEST_OPEN:
            return
        try:
            activity.unbind(on_activity_result=_on_result)
        except Exception:
            pass
        try:
            if result_code != -1 or data is None:
                on_error("已取消选择文件")
                return
            uri = data.getData()
            if uri is None:
                on_error("没有取到文件")
                return
            content = _android_read_bytes(uri)
            name = str(uri.getLastPathSegment() or "backup.mbak")
            dest = _temp_copy_name(name)
            dest.write_bytes(content)
            if accept and not name.lower().endswith(accept):
                on_error(f"请选择 {accept} 备份文件（当前：{name}）")
                return
            on_ready(dest)
        except Exception as exc:
            on_error(f"读取文件失败：{exc}")

    try:
        activity.bind(on_activity_result=_on_result)
        PythonActivity.mActivity.startActivityForResult(intent, REQUEST_OPEN)
    except Exception as exc:  # pragma: no cover
        on_error(f"无法打开系统文件选择器：{exc}")


def _android_save(default_name, source: Path, on_done, on_error) -> None:
    try:
        from android import activity  # type: ignore
        from jnius import autoclass  # type: ignore

        Intent = autoclass("android.content.Intent")
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        intent = Intent(Intent.ACTION_CREATE_DOCUMENT)
        intent.addCategory(Intent.CATEGORY_OPENABLE)
        intent.setType("application/octet-stream")
        intent.putExtra(Intent.EXTRA_TITLE, default_name)
    except Exception as exc:  # pragma: no cover
        on_error(f"当前环境不支持系统文件保存：{exc}")
        return

    def _on_result(request_code, result_code, data):  # pragma: no cover - 需真机
        if request_code != REQUEST_SAVE:
            return
        try:
            activity.unbind(on_activity_result=_on_result)
        except Exception:
            pass
        try:
            if result_code != -1 or data is None:
                on_error("已取消保存")
                return
            uri = data.getData()
            if uri is None:
                on_error("没有取到保存位置")
                return
            _android_write_bytes(uri, Path(source).read_bytes())
            on_done(str(uri))
        except Exception as exc:
            on_error(f"写入文件失败：{exc}")

    try:
        activity.bind(on_activity_result=_on_result)
        PythonActivity.mActivity.startActivityForResult(intent, REQUEST_SAVE)
    except Exception as exc:  # pragma: no cover
        on_error(f"无法打开系统保存对话框：{exc}")


# ---------------------------------------------------------------- 桌面回退


def _desktop_open(on_ready, on_error, accept: str) -> None:
    from kivy.uix.boxlayout import BoxLayout
    from kivy.uix.button import Button
    from kivy.uix.filechooser import FileChooserListView
    from kivy.uix.popup import Popup

    box = BoxLayout(orientation="vertical", padding=8, spacing=6)
    chooser = FileChooserListView(filters=[f"*{accept}", "*"], path=str(Path.home()))
    box.add_widget(chooser)
    row = BoxLayout(size_hint_y=None, height=44, spacing=6)
    ok = Button(text="用这个文件", size_hint_y=None, height=44)
    cancel = Button(text="取消", size_hint_y=None, height=44)
    row.add_widget(ok)
    row.add_widget(cancel)
    box.add_widget(row)
    popup = Popup(title="选择备份文件", content=box, size_hint=(0.9, 0.9))

    def _pick(*_args):
        selection = list(chooser.selection or [])
        if not selection:
            return
        popup.dismiss()
        on_ready(Path(selection[0]))

    ok.bind(on_release=_pick)
    cancel.bind(on_release=lambda *_: popup.dismiss())
    popup.open()


def _desktop_save(default_name, source: Path, on_done, on_error) -> None:
    from kivy.uix.boxlayout import BoxLayout
    from kivy.uix.button import Button
    from kivy.uix.filechooser import FileChooserListView
    from kivy.uix.popup import Popup

    box = BoxLayout(orientation="vertical", padding=8, spacing=6)
    chooser = FileChooserListView(path=str(Path.home()), dirselect=True)
    box.add_widget(chooser)
    row = BoxLayout(size_hint_y=None, height=44, spacing=6)
    ok = Button(text="保存到该目录", size_hint_y=None, height=44)
    cancel = Button(text="取消", size_hint_y=None, height=44)
    row.add_widget(ok)
    row.add_widget(cancel)
    box.add_widget(row)
    popup = Popup(title=f"导出备份：{default_name}", content=box, size_hint=(0.9, 0.9))

    def _save(*_args):
        target_dir = Path(chooser.path)
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            dest = target_dir / default_name
            shutil.copyfile(source, dest)
        except OSError as exc:
            on_error(f"保存失败：{exc}")
            return
        popup.dismiss()
        on_done(str(dest))

    ok.bind(on_release=_save)
    cancel.bind(on_release=lambda *_: popup.dismiss())
    popup.open()
