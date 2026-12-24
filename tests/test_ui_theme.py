"""界面主题 / 中文字体绑定 / 新手示例数据的回归测试（离线无头模式）。

对应本次修复的两个问题：
1. 界面未绑定中文字体，缺字环境会出现方块或空白（用户反馈的"乱码"）；
2. 新手不知道如何填写，需要一条可直接跑通主流程的示例数据。
"""

from __future__ import annotations

import os
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PySide6 = pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.interest import LprTable  # noqa: E402
from app.rules.engine import RuleSet  # noqa: E402
from app.service import params_from_settings, run_workflow  # noqa: E402
from app.storage.db import Database  # noqa: E402
from app.ui.guide import build_sample_case  # noqa: E402
from app.ui.theme import ACCENTS, DEFAULT_ACCENT, apply_theme, pick_cjk_family  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_theme_binds_installed_cjk_font(qapp):
    family = apply_theme(qapp, DEFAULT_ACCENT)
    installed = pick_cjk_family()
    if not installed:
        pytest.skip("当前环境未安装中文字体，跳过字体绑定断言")
    assert family == installed
    assert qapp.font().families()[0] == installed


def test_accent_switch_rewrites_stylesheet(qapp):
    apply_theme(qapp, "teal")
    teal_main = ACCENTS["teal"][1]
    assert teal_main in qapp.styleSheet()
    apply_theme(qapp, DEFAULT_ACCENT)
    assert ACCENTS[DEFAULT_ACCENT][1] in qapp.styleSheet()


def test_guide_sample_case_walks_through_main_flow(tmp_path):
    """新手引导写入的示例数据必须能直接核算、复核通过，否则引导会误导用户。"""
    db = Database(tmp_path / "guide.db", "Guide-Test-123").open()
    try:
        workflow = run_workflow(
            cases=[build_sample_case()],
            cutoff=date(2025, 3, 31),
            lpr=LprTable([]),
            rule_set=RuleSet.load(),
            confirmations={},
            params=params_from_settings(db.all_settings()),
            meta={"operator": "测试"},
        )
        assert len(workflow.results) == 2
        assert workflow.review.passed, workflow.review.summary()
        assert all(r.total_outstanding > 0 for r in workflow.results)
    finally:
        db.close()
