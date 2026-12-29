"""数据备份与恢复。

备份文件用独立口令加密，完全在本机生成；恢复前会校验文件头与口令，
错误口令不会改动现有数据，恢复过程还会自动留一份 .before-restore 副本。
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from kivy.metrics import dp

from . import file_picker


class BackupMixin:
    """备份页交互（由 ExecFundApp 组装）。"""

    def _backup_dir(self) -> Path:
        path = self.db_path().parent / "backups"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def refresh_backup_list(self) -> None:
        if self.sm is None or self.controller is None:
            return
        old = getattr(self, "_external_backup", None)
        if old is not None:
            file_picker.cleanup_temp(old)
        files = sorted(self._backup_dir().glob("*.mbak"), reverse=True)
        screen = self.sm.get_screen("backup")
        names = [f.name for f in files] or ["（本机暂无备份）"]
        screen.ids.backup_sp.values = names
        screen.ids.backup_sp.text = names[0]
        screen.ids.backup_msg.text = (
            f"本机已有 {len(files)} 份备份，最近一份：{names[0]}" if files else "本机还没有备份文件。"
        )
        self._external_backup = None

    def _backup_target(self) -> Path:
        stamp = date.today().strftime("%Y%m%d")
        target = self._backup_dir() / f"execfund-{stamp}.mbak"
        index = 1
        while target.exists():
            target = self._backup_dir() / f"execfund-{stamp}-{index}.mbak"
            index += 1
        return target

    def create_backup_now(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        if not self._begin_op("backup"):
            return
        try:
            screen = self.sm.get_screen("backup")
            password = screen.ids.backup_pw.text
            try:
                out = self.controller.create_backup(self._backup_target(), password)
            except Exception as exc:
                screen.ids.backup_msg.text = str(exc)
                self.toast("备份失败：口令至少 6 位")
                return
            screen.ids.backup_msg.text = f"备份已保存：{out}"
            self.refresh_backup_list()
            self.toast("加密备份已生成")
        finally:
            self._end_op("backup")

    def create_backup_and_save(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        if not self._begin_op("backup"):
            return
        try:
            screen = self.sm.get_screen("backup")
            try:
                out = self.controller.create_backup(self._backup_target(), screen.ids.backup_pw.text)
            except Exception as exc:
                screen.ids.backup_msg.text = str(exc)
                return
            screen.ids.backup_msg.text = f"备份已生成：{out.name}，请选择保存位置……"

            def _done(target: str) -> None:
                screen.ids.backup_msg.text = f"备份已另存：{target}"
                self.toast("备份已另存")

            def _fail(message: str) -> None:
                screen.ids.backup_msg.text = f"{message}（备份已保存在本机：{out}）"

            file_picker.choose_save_file(out.name, out, _done, _fail)
        finally:
            self._end_op("backup")

    def pick_backup_file(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        screen = self.sm.get_screen("backup")

        def _picked(path: Path) -> None:
            self._external_backup = path
            screen.ids.backup_msg.text = f"已选择外部备份：{path.name}（确认恢复将覆盖当前数据）"

        def _failed(message: str) -> None:
            screen.ids.backup_msg.text = message

        file_picker.choose_open_file(_picked, _failed)

    def confirm_restore_backup(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        screen = self.sm.get_screen("backup")
        source = getattr(self, "_external_backup", None)
        if source is None:
            name = screen.ids.backup_sp.text
            if not name or name.startswith("（"):
                screen.ids.backup_msg.text = "本机没有备份，请先「选择手机里的备份文件」。"
                return
            source = self._backup_dir() / name
        password = screen.ids.restore_pw.text

        def _do() -> None:
            if not self._begin_op("backup"):
                return
            try:
                external = getattr(self, "_external_backup", None)
                try:
                    self.controller.restore_backup(source, password)
                except Exception as exc:
                    # 恢复失败：SAF 临时副本不再保留（避免残留与误重试），原数据库未被改动
                    if external is not None:
                        file_picker.cleanup_temp(external)
                        self._external_backup = None
                    screen.ids.backup_msg.text = f"恢复失败：{exc}（原有数据未被改动）"
                    self.toast("恢复失败，原数据仍在")
                    return
                if external is not None:
                    file_picker.cleanup_temp(external)
                    self._external_backup = None
                self._last_export_paths = {}
                self._last_export_uris = {}
                screen.ids.backup_msg.text = "已从备份恢复数据，请重新进入核算。"
                self.refresh_home()
                self.refresh_history()
                self.refresh_backup_list()
                self.sync_settings_ui()
                self.toast("数据已恢复")
            finally:
                self._end_op("backup")

        self.confirm(
            "从备份恢复",
            f"将用「{Path(source).name}」覆盖当前本机数据。\n"
            "原数据会自动留一份 .before-restore 副本；口令错误不会改动任何数据。",
            _do,
        )
