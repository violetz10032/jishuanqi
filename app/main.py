"""程序入口。"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from .storage.crypto import EncryptionError, EncryptionUnavailable
from .storage.db import HAVE_ENCRYPTION, Database
from .storage import repo
from .ui.dialogs import PassphraseDialog
from .ui.main_window import MainWindow
from .ui.theme import DEFAULT_ACCENT, apply_theme
from .version import APP_NAME, APP_VERSION


def default_db_path() -> Path:
    env = os.environ.get("EXECFUND_DB")
    if env:
        return Path(env)
    return Path.home() / "执行款核算与分配工具" / "data.db"


def open_database(db_path: Path, allow_plaintext: bool) -> Database | None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not db_path.exists()

    if not HAVE_ENCRYPTION and not allow_plaintext:
        QMessageBox.critical(
            None,
            "缺少加密能力",
            "未检测到可用的数据库加密后端，为避免以明文保存案件数据，程序拒绝启动。\n"
            "请确认已安装 cryptography 或 sqlcipher3；确需在无加密环境演示时，可使用 --plaintext 参数。",
        )
        return None

    passphrase = os.environ.get("EXECFUND_PASS")
    attempts = 0
    while True:
        if not passphrase:
            dlg = PassphraseDialog(is_new and attempts == 0)
            if dlg.exec() != QDialog.Accepted:
                return None
            passphrase = dlg.passphrase()
        db = Database(db_path, passphrase, allow_plaintext=allow_plaintext)
        try:
            db.open()
            return db
        except EncryptionUnavailable as exc:
            if "口令错误" in str(exc) or "损坏" in str(exc):
                attempts += 1
                if attempts >= 3:
                    QMessageBox.critical(None, "打开失败", str(exc))
                    return None
                QMessageBox.warning(None, "口令错误", "口令错误，请重新输入。")
                passphrase = os.environ.get("EXECFUND_PASS")
                if passphrase:
                    return None
                continue
            QMessageBox.critical(None, "打开失败", str(exc))
            return None
        except EncryptionError as exc:
            QMessageBox.critical(None, "打开失败", str(exc))
            return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {APP_VERSION}")
    parser.add_argument("--db", default=None, help="数据库文件路径")
    parser.add_argument("--plaintext", action="store_true", help="允许无加密运行（不推荐）")
    args = parser.parse_args(argv)

    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)

    db_path = Path(args.db) if args.db else default_db_path()
    db = open_database(db_path, args.plaintext)
    if db is None:
        return 1

    # 统一字体与配色：显式绑定系统中文字体，避免缺少默认中文字体的环境出现方块/乱码
    apply_theme(app, db.get_setting("ui_accent", DEFAULT_ACCENT))

    window = MainWindow(db)
    window.show()
    # 首次使用（没有任何案件）自动打开新手引导，可直接填入示例数据走一遍流程
    if not repo.list_cases(db):
        window.show_guide(first_run=True)
    code = app.exec()
    db.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
