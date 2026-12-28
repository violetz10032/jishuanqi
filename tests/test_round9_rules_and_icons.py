"""第九轮测试：分配规则补充核验（生效法律文书效力、破产移送四态区分、自然人参与分配与依据核查）与新应用图标接入验收。"""

from __future__ import annotations

import configparser
import os
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.models import (
    DEBTOR_LEGAL_PERSON,
    DEBTOR_NATURAL,
    DEBTOR_OTHER_ORG,
    Claim,
)
from app.mobile.controller import open_session

REPO_ROOT = Path(__file__).resolve().parent.parent


def _corp_two_cases(mc):
    c1 = mc.new_case("（2026）执901号", "正源建材公司", debtor_type=DEBTOR_LEGAL_PERSON)
    c1.judgment_no = "（2025）民初901号"
    c1.measure_date = date(2025, 3, 10)
    c1.claims.append(Claim(id="cl-901", creditor="申请执行人甲", principal=Decimal("100000")))
    mc.save_case(c1)

    c2 = mc.new_case("（2026）执902号", "正源建材公司", debtor_type=DEBTOR_LEGAL_PERSON)
    c2.judgment_no = "（2025）民初902号"
    c2.measure_date = date(2025, 5, 20)
    c2.claims.append(Claim(id="cl-902", creditor="申请执行人乙", principal=Decimal("80000")))
    mc.save_case(c2)
    return c1, c2


def _natural_two_cases(mc, debtor_type: str = DEBTOR_NATURAL):
    c1 = mc.new_case("（2026）执911号", "孙某", debtor_type=debtor_type)
    c1.judgment_no = "（2025）民初911号"
    c1.measure_date = date(2025, 4, 1)
    c1.claims.append(Claim(id="cl-911", creditor="出借人甲", principal=Decimal("90000")))
    mc.save_case(c1)

    c2 = mc.new_case("（2026）执912号", "孙某", debtor_type=debtor_type)
    c2.judgment_no = "（2025）民初912号"
    c2.measure_date = date(2025, 6, 1)
    c2.claims.append(Claim(id="cl-912", creditor="出借人乙", principal=Decimal("60000")))
    mc.save_case(c2)
    return c1, c2


# ---------------------------------------------------------------- 1. 企业法人 R-02：执行依据编号 ≠ 生效法律文书与执行效力


def test_r02_judgment_number_alone_without_enforceability_is_blocked(tmp_path):
    """即使录有两份不同执行依据编号，但未核实「生效法律文书及强制执行效力」时，必须拦截自动确定。"""
    session = open_session(tmp_path / "r9_basis.db", "R9Pass-111")
    try:
        mc = session.controller
        c1, c2 = _corp_two_cases(mc)
        res = mc.assess_distribution_options(
            cases=[c1, c2],
            enforcement_basis_verified=False,
            same_debtor_verified=True,
            security_interest_status="no",
            bankruptcy_transfer_status="parties_refused",
            measure_dates_verified=True,
            facts={"bankruptcy_accepted": "no", "cross_criminal": "no"},
        )
        assert res["status"] == "undetermined"
        assert res["auto_determined"] is False
        assert res["allowed_modes"] == []
        assert res["allow_draft"] is True
        assert any("执行效力" in m for m in res["missing_prerequisites"])
    finally:
        session.store.close()


# ---------------------------------------------------------------- 2. 企业法人 R-02：破产移送四态区分


def test_r02_bankruptcy_transfer_four_states_distinguished(tmp_path):
    """破产移送必须明确区分：当事人不同意移送、住所地法院不受理、已受理破产、未知。"""
    session = open_session(tmp_path / "r9_bk4.db", "R9Pass-222")
    try:
        mc = session.controller
        c1, c2 = _corp_two_cases(mc)
        common = dict(
            cases=[c1, c2],
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
            measure_dates_verified=True,
            facts={"bankruptcy_accepted": "no", "cross_criminal": "no"},
        )

        # (1) 当事人不同意移送破产 → 符合《民诉法解释》第514条前段
        r_refused = mc.assess_distribution_options(**common, bankruptcy_transfer_status="parties_refused")
        assert r_refused["status"] == "guided_sequential"
        assert r_refused["auto_determined"] is True
        assert r_refused["recommended_mode"] == "sequential"
        assert "当事人不同意移送破产" in r_refused["rule_ref"]
        assert "当事人不同意移送破产" in r_refused["summary"]

        # (2) 住所地法院不受理破产 → 符合《民诉法解释》第514条后段
        r_declined = mc.assess_distribution_options(**common, bankruptcy_transfer_status="court_declined")
        assert r_declined["status"] == "guided_sequential"
        assert r_declined["auto_determined"] is True
        assert r_declined["recommended_mode"] == "sequential"
        assert "住所地法院不受理破产" in r_declined["rule_ref"]
        assert "住所地法院不受理破产" in r_declined["summary"]

        # (3) 法院已受理破产 → 绝对阻断普通民事执行顺序受偿（R-10）
        r_accepted = mc.assess_distribution_options(**common, bankruptcy_transfer_status="bankruptcy_accepted")
        assert r_accepted["status"] == "undetermined"
        assert r_accepted["auto_determined"] is False
        assert r_accepted["allowed_modes"] == []
        assert r_accepted["allow_draft"] is True
        assert "R-10" in r_accepted["rule_ref"]
        assert any("已受理破产" in m for m in r_accepted["missing_prerequisites"])

        # (4) 未知 → 拦截自动确定，提示逐项区分四种破产移送状态
        r_unknown = mc.assess_distribution_options(**common, bankruptcy_transfer_status="unknown")
        assert r_unknown["status"] == "undetermined"
        assert r_unknown["auto_determined"] is False
        assert r_unknown["allowed_modes"] == []
        assert r_unknown["allow_draft"] is True
        assert any("当事人不同意移送破产" in m and "住所地法院不受理破产" in m for m in r_unknown["missing_prerequisites"])

        # 反例：模糊旧值（未明确区分具体情形）也不应绕过审查
        r_vague = mc.assess_distribution_options(**common, bankruptcy_transfer_status="no_transfer_or_unaccepted")
        assert r_vague["status"] == "undetermined"
        assert r_vague["auto_determined"] is False
    finally:
        session.store.close()


# ---------------------------------------------------------------- 3. 自然人及其他组织：参与分配条件与执行依据核查


@pytest.mark.parametrize("debtor_type", [DEBTOR_NATURAL, DEBTOR_OTHER_ORG])
def test_natural_and_other_org_checks_participation_conditions_and_basis(tmp_path, debtor_type):
    """自然人与其他组织：无论选「符合参与分配」还是「未进入参与分配」，均须核查执行依据效力及参与分配法定条件。"""
    session = open_session(tmp_path / f"r9_nat_{debtor_type}.db", "R9Pass-333")
    try:
        mc = session.controller
        c1, c2 = _natural_two_cases(mc, debtor_type=debtor_type)

        # 3a. 选「符合参与分配」但未核实执行依据效力 → 拦截
        r_yes_no_basis = mc.assess_distribution_options(
            cases=[c1, c2],
            participation_status="yes",
            participation_conditions_verified=True,
            enforcement_basis_verified=False,
            same_debtor_verified=True,
            security_interest_status="no",
        )
        assert r_yes_no_basis["status"] == "undetermined"
        assert r_yes_no_basis["auto_determined"] is False
        assert r_yes_no_basis["allow_draft"] is True
        assert any("执行效力" in m for m in r_yes_no_basis["missing_prerequisites"])

        # 3b. 选「符合参与分配」但未核实参与分配法定条件 → 拦截
        r_yes_no_cond = mc.assess_distribution_options(
            cases=[c1, c2],
            participation_status="yes",
            participation_conditions_verified=False,
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
        )
        assert r_yes_no_cond["status"] == "undetermined"
        assert r_yes_no_cond["auto_determined"] is False
        assert any("参与分配法定条件" in m for m in r_yes_no_cond["missing_prerequisites"])

        # 3c. 选「符合参与分配」但缺少执行依据编号 → 拦截
        c2.judgment_no = ""
        mc.save_case(c2)
        r_yes_missing_jno = mc.assess_distribution_options(
            cases=[c1, c2],
            participation_status="yes",
            participation_conditions_verified=True,
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
        )
        assert r_yes_missing_jno["status"] == "undetermined"
        assert any("缺少执行依据文号" in m for m in r_yes_missing_jno["missing_prerequisites"])

        # 补回执行依据编号并核实全部参与分配前提 → 允许按 R-01 比例试算
        c2.judgment_no = "（2025）民初912号"
        mc.save_case(c2)
        r_yes_ok = mc.assess_distribution_options(
            cases=[c1, c2],
            participation_status="yes",
            participation_conditions_verified=True,
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
        )
        assert r_yes_ok["status"] == "guided_proportional"
        assert r_yes_ok["auto_determined"] is True
        assert r_yes_ok["recommended_mode"] == "proportional"

        # 3d. 选「未进入参与分配」且核实其他项但未核实执行依据效力 → 仍不得推导顺序受偿
        r_no_missing_basis = mc.assess_distribution_options(
            cases=[c1, c2],
            participation_status="no",
            enforcement_basis_verified=False,
            same_debtor_verified=True,
            security_interest_status="no",
            no_participation_verified=True,
            measure_dates_verified=True,
        )
        assert r_no_missing_basis["status"] == "undetermined"
        assert r_no_missing_basis["auto_determined"] is False
        assert any("执行效力" in m for m in r_no_missing_basis["missing_prerequisites"])
    finally:
        session.store.close()


# ---------------------------------------------------------------- 4. 新应用图标资源、安全区与 Buildozer 打包配置校验


def test_new_app_icons_and_buildozer_config_complete():
    """验证基准原图、旧式图标、Adaptive 前后景、单色主题图标、API 33 XML 与 buildozer.spec 均完整一致。"""
    PIL_Image = pytest.importorskip("PIL.Image")

    source_png = REPO_ROOT / "assets" / "icon-source.png"
    app_icon = REPO_ROOT / "assets" / "app_icon.png"
    legacy_png = REPO_ROOT / "assets" / "android" / "icon.png"
    fg_png = REPO_ROOT / "assets" / "android" / "icon_foreground.png"
    bg_png = REPO_ROOT / "assets" / "android" / "icon_background.png"
    mono_png = REPO_ROOT / "assets" / "android" / "icon_monochrome.png"
    v33_xml = REPO_ROOT / "assets" / "android" / "icon_v33.xml"

    for p in (source_png, app_icon, legacy_png, fg_png, bg_png, mono_png, v33_xml):
        assert p.is_file() and p.stat().st_size > 100, f"缺少或损坏的图标资源：{p}"

    assert PIL_Image.open(source_png).size == (1024, 1024)
    assert PIL_Image.open(app_icon).size == (256, 256)

    for p in (legacy_png, fg_png, bg_png, mono_png):
        assert PIL_Image.open(p).size == (512, 512), f"Android 图标尺寸应为 512x512：{p}"

    # Adaptive 背景：满幅宝蓝，四角均无白底（B 明显大于 R）
    bg = PIL_Image.open(bg_png).convert("RGB")
    for pt in [(8, 8), (504, 8), (8, 504), (504, 504), (256, 256)]:
        r, g, b = bg.getpixel(pt)
        assert b > r + 80, f"背景在 {pt} 非宝蓝色（防白角）：RGB=({r},{g},{b})"

    # Adaptive 前景与单色图标：最外圈 12% 区域全透明（确保主体严格在 66/108 安全区内不被圆形/圆角裁切）
    for p in (fg_png, mono_png):
        im = PIL_Image.open(p).convert("RGBA")
        alpha = im.split()[3]
        for pt in [(10, 10), (256, 10), (10, 256), (502, 256), (256, 502), (502, 502)]:
            assert alpha.getpixel(pt) == 0, f"{p.name} 外圈安全边距 {pt} 不透明（可能被圆形裁切）"
        # 中心区域有非透明主体
        assert alpha.getbbox() is not None

    # API 33 adaptive-icon XML 合法且同时引用 background/foreground/monochrome
    root = ET.fromstring(v33_xml.read_text(encoding="utf-8"))
    assert root.tag == "adaptive-icon"
    tags = {child.tag for child in root}
    assert {"background", "foreground", "monochrome"}.issubset(tags)

    # buildozer.spec 实际配置了旧式图标、Adaptive 前后景和 API 33 单色资源
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(REPO_ROOT / "buildozer.spec", encoding="utf-8")
    app_sec = cfg["app"]
    assert "assets/android/icon.png" in app_sec.get("icon.filename", "")
    assert "assets/android/icon_foreground.png" in app_sec.get("icon.adaptive_foreground.filename", "")
    assert "assets/android/icon_background.png" in app_sec.get("icon.adaptive_background.filename", "")
    add_res = app_sec.get("android.add_resources", "")
    assert "assets/android/icon_monochrome.png:mipmap/icon_monochrome.png" in add_res
    assert "assets/android/icon_v33.xml:mipmap-anydpi-v33/icon.xml" in add_res


# ---------------------------------------------------------------- 5. 无头 Kivy：登录/首页/设置统一新图标 + 破产四态弹窗


def test_round9_kivy_unified_app_icons_and_prereq_popup(tmp_path):
    """登录页、首页标题栏、设置页均统一加载新应用图标，且前置条件弹窗展示破产移送四态区分与生效效力核查。"""
    pytest.importorskip("kivy")
    from kivy.clock import Clock
    from kivy.core.window import Window

    from app.mobile.app import ExecFundApp
    from app.mobile.ui_base import AppPopup

    def tick(n: int = 6) -> None:
        for _ in range(n):
            Clock.tick()

    old_db = os.environ.get("EXECFUND_MOBILE_DB")
    os.environ["EXECFUND_MOBILE_DB"] = str(tmp_path / "ui_r9.db")
    try:
        Window.size = (412, 860)
        app = ExecFundApp()
        root = app.build()
        Window.add_widget(root)
        tick()

        # 统一图标路径存在且在登录页、首页、设置页均正确绑定
        assert app.app_icon_path.endswith("assets/app_icon.png")
        assert Path(app.app_icon_path).is_file()
        assert app.sm.get_screen("login").ids.login_app_icon.source == app.app_icon_path
        assert app.sm.get_screen("home").ids.home_app_icon.source == app.app_icon_path
        assert app.sm.get_screen("settings").ids.settings_app_icon.source == app.app_icon_path

        app.on_unlock("R9UiPass-999", "R9UiPass-999")
        app._dismiss_open_popups()
        tick()

        # 切到设置页检查图标加载与无残影
        app.goto_settings()
        tick()
        assert app.sm.current == "settings"
        assert app.sm.get_screen("settings").ids.settings_app_icon.opacity == 1

        # 造企业法人多案，打开前置条件弹窗检查破产移送四态按钮文案
        mc = app.controller
        _corp_two_cases(mc)
        app.goto_quick_calc()
        app.refresh_quick_cases(preferred_debtor="正源建材公司")
        tick()
        app.open_rule_prereq_popup(scope="quick")
        tick()
        popups = [w for w in Window.children if isinstance(w, AppPopup)]
        assert len(popups) == 1
        all_texts = [getattr(w, "text", "") for w in popups[0].walk()]
        joined = "\n".join(all_texts)
        for expected in (
            "生效法律文书及强制执行效力",
            "当事人不同意移送",
            "住所地法院不受理",
            "已受理破产",
            "未知／待核实",
        ):
            assert expected in joined, f"前置核实弹窗缺少选项：{expected}"
        app._dismiss_open_popups()
        tick()

        app.on_stop()
        Window.remove_widget(root)
    finally:
        if old_db is None:
            os.environ.pop("EXECFUND_MOBILE_DB", None)
        else:
            os.environ["EXECFUND_MOBILE_DB"] = old_db
