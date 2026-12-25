"""手机端界面文案、主题与 KV 模板的静态检查。

这套测试不依赖 Kivy / PySide6，因此在 CI 里也能跑：
1. 主题色与桌面端保持同一套键，颜色换算正确；
2. 新手引导内容齐全（第一页讲清产品做什么、六步流程、逐项填写说明）；
3. 示例数据能被控制器直接核算、分配并导出；
4. 各界面模块里引用的每个 id / app 属性 / 控件类都真实存在（防止改 KV 后运行时报错）；
5. KV 中没有超窄屏放不下的固定宽度（避免小屏元素被裁掉点不到）。
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.mobile import guide, theme
from app.mobile.controller import open_session

MOBILE_DIR = Path(__file__).resolve().parents[1] / "app" / "mobile"
UI_FILES = sorted(
    [MOBILE_DIR / "app.py"] + list(MOBILE_DIR.glob("ui_*.py")) + list(MOBILE_DIR.glob("actions_*.py"))
)
KV_PATTERN = re.compile(r'KV_[A-Z_]* = """(.*?)"""', re.S)
KV_BLOCK = re.compile(r'KV_[A-Z_]* = """.*?"""', re.S)


def _sources() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in UI_FILES)


def _kv_text() -> str:
    text = _sources()
    blocks = KV_PATTERN.findall(text)
    assert blocks, "未找到 KV 模板"
    return "\n".join(blocks)


def _python_part() -> str:
    return KV_BLOCK.sub("", _sources())


# ---------------------------------------------------------------- 主题


def test_theme_keys_match_desktop():
    assert set(theme.ACCENTS) == {"indigo", "teal", "crimson", "violet", "slate"}
    assert theme.normalize_accent("") == theme.DEFAULT_ACCENT
    assert theme.normalize_accent("Teal") == "teal"
    assert theme.normalize_accent("不存在") == theme.DEFAULT_ACCENT
    assert theme.accent_label("teal") == "墨绿"


def test_rgba_conversion():
    assert theme.rgba("#FFFFFF") == [1.0, 1.0, 1.0, 1.0]
    assert theme.rgba("#000000", 0.5) == [0.0, 0.0, 0.0, 0.5]
    assert abs(theme.rgba("3B4BD8")[0] - 0x3B / 255) < 1e-9
    try:
        theme.rgba("zzz")
    except ValueError:
        pass
    else:  # pragma: no cover - 明确要求非法颜色报错
        raise AssertionError("非法颜色应报错")


def test_palette_contains_all_ui_colors():
    pal = theme.palette("crimson")
    for key in ("accent_main", "accent_soft", "accent_tint", "screen_bg", "card_bg",
                "surface_soft", "border", "text", "muted", "danger", "warn", "disabled"):
        assert key in pal, key
        assert len(pal[key]) == 4
    # 主色必须真的随主题变化，否则等于没做个性化
    assert theme.palette("crimson")["accent_main"] != theme.palette("teal")["accent_main"]


# ---------------------------------------------------------------- 新手引导


def test_guide_pages_cover_product_and_flow():
    pages = guide.guide_pages()
    assert len(pages) >= 5
    joined = "".join(title + body for title, body in pages)
    for keyword in ("算清楚", "分得清", "出得来", "勾选确认", "核算", "分配", "导出"):
        assert keyword in joined, keyword
    # 最后一页由字段速查表生成，必须带上每个输入项的填写示例
    assert "每个空怎么填" in pages[-1][0]
    for _where, field, _how, sample in guide.FIELD_ROWS:
        assert field in pages[-1][1], field
        assert sample in pages[-1][1], sample


def test_guide_field_rows_explain_key_inputs():
    fields = {row[1]: row for row in guide.FIELD_ROWS}
    for name in ("执行案号", "被执行人", "主体类型", "生效日/履行天数", "本金/费用/固定利息",
                 "计息起算日", "年利率或 LPR 倍数", "清偿记录", "优先权", "核算截止日", "到位款项"):
        assert name in fields, name
    # 每一行都要有"怎么填"和示例，否则新手还是不知道填什么
    for _where, _field, how, sample in guide.FIELD_ROWS:
        assert how.strip(), "缺少填写说明"
        assert sample.strip(), "缺少示例"


def test_payment_kind_mapping():
    assert guide.payment_kind_code("扣划") == "seizure"
    assert guide.payment_kind_code("主动履行") == "voluntary"
    assert guide.payment_kind_code("seizure") == "seizure"
    assert guide.payment_kind_code("") == "voluntary"
    assert guide.payment_kind_code("看不懂的方式") == "voluntary"
    assert guide.payment_kind_label("auction") == "拍卖变卖"
    assert guide.payment_kind_label("unknown") == "主动履行"


# ---------------------------------------------------------------- 示例数据可算可导出


def test_sample_case_runs_through_mobile_controller(tmp_path):
    session = open_session(tmp_path / "guide.db", "Guide-Pass-123")
    try:
        c = session.controller
        c.repo.save_case(guide.build_sample_case())
        c.refresh()
        assert len(c.cases) == 1
        wf = c.compute(
            date(2025, 12, 31),
            facts_extra={"bankruptcy_accepted": False, "cross_criminal": False},
        )
        assert wf is not None, c.last_error
        assert len(wf.results) == 2
        assert all(Decimal(r.total_outstanding) >= 0 for r in wf.results)

        dist = c.distribute("60000", "500", court_costs="2300")
        assert dist is not None, c.last_error
        assert dist.distributable == Decimal("57200.00")
        assert c.review_passed()

        # 第二阶段起：正式导出还须确认适用规则、核实关键事实并记录复核人/时间/说明
        from helpers import complete_formal_review

        complete_formal_review(c, actor="导引示例复核人")
        paths = c.export(tmp_path / "out")
        assert set(paths) >= {"word", "excel", "pdf", "minutes"}
        for path in paths.values():
            assert path.exists() and path.stat().st_size > 1000
    finally:
        session.store.close()


# ---------------------------------------------------------------- KV 静态一致性


def test_ids_used_in_python_are_declared_in_kv():
    kv = _kv_text()
    declared = set(re.findall(r"^\s*id:\s*([A-Za-z_][\w]*)", kv, re.M))
    used = set(re.findall(r"\.ids\.([A-Za-z_][\w]*)", _python_part()))
    missing = used - declared
    assert not missing, f"Python 里用到的 id 未在 KV 声明：{sorted(missing)}"


def test_kv_app_attributes_and_handlers_exist():
    kv = _kv_text()
    py = _python_part()
    used = set(re.findall(r"\bapp\.([A-Za-z_][\w]*)", kv))
    for name in sorted(used):
        defined = (
            re.search(rf"^\s*{name}\s*=\s*", py, re.M)
            or re.search(rf"^\s*def {name}\(", py, re.M)
        )
        assert defined, f"KV 引用的 app.{name} 在 ExecFundApp 中不存在"


KIVY_WIDGETS = {
    "BoxLayout",
    "Button",
    "CheckBox",
    "GridLayout",
    "Label",
    "Popup",
    "Screen",
    "ScreenManager",
    "ScrollView",
    "Spinner",
    "TextInput",
    "Widget",
    # canvas 绘图指令不算控件
    "Color",
    "Ellipse",
    "Line",
    "Rectangle",
    "RoundedRectangle",
}


def test_kv_classes_exist_in_module():
    kv = _kv_text()
    py = _python_part()
    rule_classes = set(re.findall(r"^<([A-Za-z_][\w]*)>:", kv, re.M))
    used_classes = set(re.findall(r"^\s{4,}([A-Z][A-Za-z0-9_]*):\s*$", kv, re.M))
    for name in sorted(rule_classes | (used_classes - KIVY_WIDGETS)):
        assert re.search(rf"^class {name}\b", py, re.M), f"KV 使用了未定义的类：{name}"


def test_kv_has_no_oversized_fixed_width():
    """手机竖屏 360dp 也能放下：KV 里不应出现超过 340dp 的固定宽度。"""
    kv = _kv_text()
    widths = [int(v) for v in re.findall(r"^\s*width:\s*dp\((\d+)\)", kv, re.M)]
    assert widths, "未找到固定宽度声明，检查正则"
    assert max(widths) <= 340, f"存在过宽固定元素：{max(widths)}dp"


def test_mobile_uses_six_step_screens_and_bottom_actions():
    """手机端采用六步单屏流程，主要按钮固定在屏幕下方，不使用 TabbedPanel。"""
    kv = _kv_text()
    assert "TabbedPanel" not in kv
    for step in ("task_new", "task_cases", "task_fund", "task_compute", "task_review", "task_export"):
        assert f'name: "{step}"' in kv, step
    assert "<StepActionBar>" in kv
    assert "第 1/6 步" in kv and "第 6/6 步" in kv
    # 首页只保留三个主要入口
    for text in ("＋ 新建核算", "历史核算", "数据备份"):
        assert text in kv, text


def test_mobile_kv_parses_when_kivy_available():
    """有 Kivy 环境时直接解析 KV 模板，捕获语法错误。"""
    import pytest

    pytest.importorskip("kivy")
    from app.mobile import app as mobile_app

    mobile_app.load_kv()
