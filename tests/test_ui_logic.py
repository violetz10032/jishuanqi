"""桌面端 UI 关键防回归测试（离线无头模式）。"""

from __future__ import annotations

import os
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PySide6 = pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.models import Case, Claim  # noqa: E402
from app.storage import repo  # noqa: E402
from app.storage.db import Database  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_new_cases_same_day_do_not_overwrite_and_dates_stay_empty(qapp, tmp_path):
    db = Database(tmp_path / "ui.db", "Ui-Test-123").open()
    win = MainWindow(db)
    try:
        win._new_case()
        win._new_case()
        assert len(repo.list_cases(db)) == 2

        # 第一个案件填届满日，第二个案件不填，切换后第二个案件日期控件应保持留空（None）
        c1, c2 = win.cases[0], win.cases[1]
        c1.expiry_date = date(2025, 5, 1)
        c2.expiry_date = None
        repo.save_case(db, c1)
        repo.save_case(db, c2)
        win._load_cases(select_id=c1.id)
        assert win.de_expiry.get_date() == date(2025, 5, 1)

        idx_c2 = next(i for i, c in enumerate(win.cases) if c.id == c2.id)
        win.lst_cases.setCurrentRow(idx_c2)
        assert win.de_expiry.get_date() is None
    finally:
        win.close()
        db.close()


def test_case_selection_scope_and_custom_weights_preserved(qapp, tmp_path):
    db = Database(tmp_path / "ui2.db", "Ui-Test-123").open()
    c1 = Case(
        id="CASE-A",
        case_no="（2025）执A号",
        debtor="张三",
        claims=[Claim(id="CL-A", creditor="银行A", principal="10000")],
    )
    c2 = Case(
        id="CASE-B",
        case_no="（2025）执B号",
        debtor="李四",
        claims=[Claim(id="CL-B", creditor="银行B", principal="20000")],
    )
    repo.save_case(db, c1)
    repo.save_case(db, c2)
    win = MainWindow(db)
    try:
        # 取消勾选李四案件，仅勾选张三案件
        for i, c in enumerate(win.cases):
            win.lst_cases.item(i).setCheckState(Qt.Checked if c.debtor == "张三" else Qt.Unchecked)
        win._run(None)
        assert win.workflow is not None
        assert len(win.workflow.cases) == 1
        assert win.workflow.cases[0].debtor == "张三"

        # 切换到自定义权重模式，填入权重并执行分配后，权重表数值应被保留而非清零
        idx_custom = win.cb_mode.findData("custom")
        win.cb_mode.setCurrentIndex(idx_custom)
        win.tb_weights.item(0, 1).setText("80")
        win.ed_amount.setText("5000")
        win._do_distribute()
        assert win.tb_weights.item(0, 1).text() == "80"
    finally:
        win.close()
        db.close()
