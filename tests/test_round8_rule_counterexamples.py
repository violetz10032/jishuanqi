"""第八轮规则反例测试：企业法人 R-02 五项前置条件 & 自然人/其他组织未进入参与分配审查。

必测 5 类反例：
1. 同一生效法律文书下多个债权人（适用 R-04 份额审查，不得自动锁定顺序受偿）；
2. 多份生效法律文书下多个债权人（逐项检验企业法人 R-02 的 5 项法定条件及自然人未进入参与分配的全部前置条件）；
3. 执行标的物存在担保物权（违反《执行规定》第55条无担保前提，拦截自动确定）；
4. 破产移送条件不明确或涉及破产移送（违反《民诉法解释》第514条前提，拦截自动确定）；
5. 参与分配条件不明确，以及仅凭勾选「未进入参与分配」不得自动认定顺序受偿；
且不能确定时拦截自动确定分配方式，但允许生成带明确「草稿／待核实」标记的试算草稿。
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal

import pytest

from app.core.models import (
    DEBTOR_LEGAL_PERSON,
    DEBTOR_NATURAL,
    DEBTOR_OTHER_ORG,
    Claim,
    Priority,
    RateSegment,
)
from app.mobile.controller import open_session

CUTOFF = date(2026, 1, 31)


def _corp_two_judgments(mc):
    c1 = mc.new_case("（2026）执801号", "华兴公司", debtor_type=DEBTOR_LEGAL_PERSON)
    c1.judgment_no = "（2025）民初801号"
    c1.measure_date = date(2025, 2, 1)
    c1.claims.append(Claim(id="cl-801", creditor="供货商甲", principal=Decimal("80000")))
    mc.save_case(c1)

    c2 = mc.new_case("（2026）执802号", "华兴公司", debtor_type=DEBTOR_LEGAL_PERSON)
    c2.judgment_no = "（2025）民初802号"
    c2.measure_date = date(2025, 5, 1)
    c2.claims.append(Claim(id="cl-802", creditor="供货商乙", principal=Decimal("60000")))
    mc.save_case(c2)
    return c1, c2


def _natural_two_judgments(mc, debtor_type=DEBTOR_NATURAL):
    c1 = mc.new_case("（2026）执811号", "赵某", debtor_type=debtor_type)
    c1.judgment_no = "（2025）民初811号"
    c1.measure_date = date(2025, 3, 1)
    c1.claims.append(Claim(id="cl-811", creditor="出借人甲", principal=Decimal("90000")))
    mc.save_case(c1)

    c2 = mc.new_case("（2026）执812号", "赵某", debtor_type=debtor_type)
    c2.judgment_no = "（2025）民初812号"
    c2.measure_date = date(2025, 6, 1)
    c2.claims.append(Claim(id="cl-812", creditor="出借人乙", principal=Decimal("60000")))
    mc.save_case(c2)
    return c1, c2


# ---------------------------------------------------------------- 1. 反例：同一生效法律文书下多个债权人


def test_counterexample_same_judgment_multiple_creditors_blocked_for_corp_and_natural(tmp_path):
    """同一生效法律文书下多个债权人（R-04）不得自动套用 R-02 或按执行措施顺序受偿。"""
    session = open_session(tmp_path / "r8_same_j.db", "R8Pass-111")
    try:
        mc = session.controller

        # 情形 1a：同一案件（同一文书）下 2 个普通债权人（企业法人）
        c_one = mc.new_case("（2026）执821号", "同文书公司", debtor_type=DEBTOR_LEGAL_PERSON)
        c_one.judgment_no = "（2025）民初821号"
        c_one.measure_date = date(2025, 3, 1)
        c_one.claims.append(Claim(id="cl-s1", creditor="债权人A", principal=Decimal("50000")))
        c_one.claims.append(Claim(id="cl-s2", creditor="债权人B", principal=Decimal("50000")))
        mc.save_case(c_one)

        res1 = mc.assess_distribution_options(
            cases=[c_one],
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
            bankruptcy_transfer_status="parties_refused",
            measure_dates_verified=True,
            facts={"bankruptcy_accepted": "no", "cross_criminal": "no"},
        )
        assert res1["status"] == "undetermined"
        assert res1["auto_determined"] is False
        assert res1["is_same_judgment_multi_creditor"] is True
        assert res1["allowed_modes"] == []
        assert res1["allow_draft"] is True
        assert "R-04" in res1["rule_ref"]

        # 情形 1b：两个执行案号但指向同一份生效法律文书号（自然人）
        ca = mc.new_case("（2026）执822号", "同文书张某", debtor_type=DEBTOR_NATURAL)
        ca.judgment_no = "（2025）民初999号"
        ca.measure_date = date(2025, 3, 1)
        ca.claims.append(Claim(id="cl-s3", creditor="共同债权人A", principal=Decimal("40000")))
        mc.save_case(ca)

        cb = mc.new_case("（2026）执823号", "同文书张某", debtor_type=DEBTOR_NATURAL)
        cb.judgment_no = "（2025）民初999号"
        cb.measure_date = date(2025, 4, 1)
        cb.claims.append(Claim(id="cl-s4", creditor="共同债权人B", principal=Decimal("60000")))
        mc.save_case(cb)

        res2 = mc.assess_distribution_options(
            cases=[ca, cb],
            participation_status="no",
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
            no_participation_verified=True,
            measure_dates_verified=True,
        )
        assert res2["status"] == "undetermined"
        assert res2["auto_determined"] is False
        assert res2["is_same_judgment_multi_creditor"] is True
        assert res2["allow_draft"] is True
        assert "R-04" in res2["rule_ref"]
    finally:
        session.store.close()


# ---------------------------------------------------------------- 2. 反例：企业法人 R-02 五项条件逐项缺漏拦截


def test_counterexample_legal_person_r02_requires_all_five_prerequisites(tmp_path):
    """多份生效法律文书下多个债权人（企业法人）：生效执行效力及各项法定条件缺任一项均拦截自动确定。"""
    session = open_session(tmp_path / "r8_r02.db", "R8Pass-222")
    try:
        mc = session.controller
        c1, c2 = _corp_two_judgments(mc)
        full_kwargs = dict(
            cases=[c1, c2],
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
            bankruptcy_transfer_status="parties_refused",
            measure_dates_verified=True,
            facts={"bankruptcy_accepted": "no", "cross_criminal": "no"},
        )

        # 全部条件齐全时允许确定 R-02 顺序受偿
        ok = mc.assess_distribution_options(**full_kwargs)
        assert ok["status"] == "guided_sequential"
        assert ok["auto_determined"] is True
        assert ok["recommended_mode"] == "sequential"
        assert ok["missing_prerequisites"] == []

        # 缺 1：同一被执行人未核实
        r_debtor = mc.assess_distribution_options(**{**full_kwargs, "same_debtor_verified": False})
        assert r_debtor["status"] == "undetermined" and r_debtor["auto_determined"] is False
        assert any("同一企业法人" in m for m in r_debtor["missing_prerequisites"])

        # 缺 2：执行标的物担保物权未核实（unknown）
        r_sec_unk = mc.assess_distribution_options(**{**full_kwargs, "security_interest_status": "unknown"})
        assert r_sec_unk["status"] == "undetermined" and r_sec_unk["auto_determined"] is False
        assert any("担保物权" in m for m in r_sec_unk["missing_prerequisites"])

        # 缺 3：破产移送条件不明确（unknown）或涉及破产移送（yes_or_pending）或已受理破产或未核实是否受理破产
        for bk_state in ("unknown", "yes_or_pending", "bankruptcy_accepted"):
            r_bk = mc.assess_distribution_options(**{**full_kwargs, "bankruptcy_transfer_status": bk_state})
            assert r_bk["status"] == "undetermined" and r_bk["auto_determined"] is False
            assert r_bk["allow_draft"] is True
            assert any("破产" in m for m in r_bk["missing_prerequisites"])
        r_bk_acc = mc.assess_distribution_options(**{**full_kwargs, "facts": {"bankruptcy_accepted": "unknown"}})
        assert r_bk_acc["status"] == "undetermined" and r_bk_acc["auto_determined"] is False

        # 缺 4：执行措施日期未核实准确
        r_date = mc.assess_distribution_options(**{**full_kwargs, "measure_dates_verified": False})
        assert r_date["status"] == "undetermined" and r_date["auto_determined"] is False
        assert any("措施" in m for m in r_date["missing_prerequisites"])

        # 缺 5：缺失执行依据文号（无法核实是否多份生效法律文书）
        c2.judgment_no = ""
        mc.save_case(c2)
        r_jno = mc.assess_distribution_options(**full_kwargs)
        assert r_jno["status"] == "undetermined" and r_jno["auto_determined"] is False
        assert any("多份不同生效法律文书" in m for m in r_jno["missing_prerequisites"])
    finally:
        session.store.close()


# ---------------------------------------------------------------- 3. 反例：执行标的物存在担保物权


def test_counterexample_security_interest_blocks_auto_determination(tmp_path):
    """执行标的物存在担保物权（无论在标的物层标记或债权优先权层录入）均拦截自动确定。"""
    session = open_session(tmp_path / "r8_sec.db", "R8Pass-333")
    try:
        mc = session.controller
        c1, c2 = _corp_two_judgments(mc)

        # 3a. 标的物层标记存在担保物权
        r_sec = mc.assess_distribution_options(
            cases=[c1, c2],
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="yes",
            bankruptcy_transfer_status="parties_refused",
            measure_dates_verified=True,
            facts={"bankruptcy_accepted": "no", "cross_criminal": "no"},
        )
        assert r_sec["status"] == "undetermined"
        assert r_sec["auto_determined"] is False
        assert r_sec["allowed_modes"] == []
        assert r_sec["allow_draft"] is True
        assert "担保物权" in r_sec["summary"]

        # 3b. 债权层录入抵押权
        c1.claims[0].priority = Priority(type="mortgage", secured_amount=Decimal("50000"), rank=1, registered=True)
        mc.save_case(c1)
        r_prio = mc.assess_distribution_options(
            cases=[c1, c2],
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
            bankruptcy_transfer_status="parties_refused",
            measure_dates_verified=True,
            facts={"bankruptcy_accepted": "no", "cross_criminal": "no"},
        )
        assert r_prio["status"] == "undetermined"
        assert r_prio["auto_determined"] is False
        assert r_prio["allow_draft"] is True
    finally:
        session.store.close()


# ---------------------------------------------------------------- 4. 反例：自然人/其他组织参与分配条件不明 & 不能仅凭「未进入参与分配」自动顺序受偿


@pytest.mark.parametrize("debtor_type", [DEBTOR_NATURAL, DEBTOR_OTHER_ORG])
def test_counterexample_natural_and_other_org_non_participation_never_auto_sequential(tmp_path, debtor_type):
    """自然人与其他组织：参与分配条件不明确，或仅选「未进入参与分配」而未核实全部前置条件时，均不得自动认定顺序受偿。"""
    session = open_session(tmp_path / f"r8_nat_{debtor_type}.db", "R8Pass-444")
    try:
        mc = session.controller
        c1, c2 = _natural_two_judgments(mc, debtor_type=debtor_type)

        # 4a. 参与分配条件不明确（unknown）
        r_unk = mc.assess_distribution_options(cases=[c1, c2], participation_status="unknown")
        assert r_unk["status"] == "undetermined"
        assert r_unk["auto_determined"] is False
        assert r_unk["allowed_modes"] == []
        assert r_unk["allow_draft"] is True

        # 4b. 仅选「未进入参与分配」→ 绝不自动认定顺序受偿！
        r_no_only = mc.assess_distribution_options(cases=[c1, c2], participation_status="no")
        assert r_no_only["status"] == "undetermined"
        assert r_no_only["auto_determined"] is False
        assert r_no_only["recommended_mode"] is None
        assert r_no_only["allow_draft"] is True
        assert any("不能仅凭选择「未进入参与分配」" in m for m in r_no_only["missing_prerequisites"])

        # 4c. 即使核实了生效效力、同一主体、无担保、措施日期，但未核实「确不适用参与分配」→ 仍拦截
        r_no_unverified = mc.assess_distribution_options(
            cases=[c1, c2],
            participation_status="no",
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
            measure_dates_verified=True,
            no_participation_verified=False,
        )
        assert r_no_unverified["status"] == "undetermined"
        assert r_no_unverified["auto_determined"] is False

        # 4d. 全部法定条件核实齐全后才允许确定按执行措施顺序试算
        r_no_ready = mc.assess_distribution_options(
            cases=[c1, c2],
            participation_status="no",
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
            measure_dates_verified=True,
            no_participation_verified=True,
        )
        assert r_no_ready["status"] == "guided_sequential"
        assert r_no_ready["auto_determined"] is True
        assert r_no_ready["recommended_mode"] == "sequential"
    finally:
        session.store.close()


# ---------------------------------------------------------------- 5. 端到端：条件不明确时拦截自动确定，但允许生成明确标记的草稿


def test_round8_kivy_undetermined_intercepts_auto_mode_but_allows_marked_draft(tmp_path):
    """无头 Kivy 端到端：破产移送条件不明 / 自然人仅点未进入参与分配时拦截自动确定，仍允许生成带显式标记的草稿并导出草稿。"""
    pytest.importorskip("kivy")
    from kivy.clock import Clock
    from kivy.core.window import Window

    from app.mobile.app import ExecFundApp
    from app.mobile.ui_base import AppPopup

    def tick(n: int = 6) -> None:
        for _ in range(n):
            Clock.tick()

    old_db = os.environ.get("EXECFUND_MOBILE_DB")
    os.environ["EXECFUND_MOBILE_DB"] = str(tmp_path / "ui_r8.db")
    try:
        Window.size = (412, 860)
        app = ExecFundApp()
        root = app.build()
        Window.add_widget(root)
        app.export_dir = lambda: (tmp_path / "out").mkdir(parents=True, exist_ok=True) or (tmp_path / "out")
        tick()

        app.on_unlock("R8UiPass-888", "R8UiPass-888")
        app._dismiss_open_popups()
        tick()
        mc = app.controller

        # 造企业法人多份文书多债权案件（破产移送、担保物权等尚未核实）
        c1, c2 = _corp_two_judgments(mc)
        c1.claims[0].interest_start = date(2025, 1, 1)
        c1.claims[0].rate_segments = [RateSegment(start=date(2025, 1, 1), annual_rate=Decimal("0.06"))]
        mc.save_case(c1)

        app.goto_quick_calc()
        app.refresh_quick_cases(preferred_debtor="华兴公司")
        tick()
        s_quick = app.sm.get_screen("quick_calc")
        assert app._quick_assessment["status"] == "undetermined"
        assert app._quick_assessment["auto_determined"] is False
        assert s_quick.ids.quick_mode.disabled is True

        # 点「查看依据」弹出待核实提示与「去核实前置条件」入口，不提供随意自选顺序
        app.open_quick_mode_picker()
        tick()
        popups = [w for w in Window.children if isinstance(w, AppPopup)]
        assert len(popups) == 1
        assert "待核实" in popups[0].title
        app._dismiss_open_popups()
        tick()

        # 允许生成明确标记的试算草稿与草稿导出，且正式导出仍严格阻断
        s_quick.ids.quick_cutoff.text = CUTOFF.isoformat()
        s_quick.ids.quick_amount.text = "50000"
        app.run_quick_calc()
        tick()
        assert "草稿" in s_quick.ids.quick_result_head.text
        assert "未自动确定分配方式" in s_quick.ids.quick_result_head.text
        assert "已拦截自动确定" in s_quick.ids.quick_risk_banner.text
        assert mc.formal_ready() is False

        app.quick_draft_export()
        tick()
        assert app._last_export_paths and all(p.exists() for p in app._last_export_paths.values())

        # 验证前置条件弹窗可正常打开与关闭
        app.goto_quick_calc()
        tick()
        app.open_rule_prereq_popup(scope="quick")
        tick()
        popups = [w for w in Window.children if isinstance(w, AppPopup)]
        assert len(popups) == 1
        assert "核实分配适用前提" in popups[0].title
        app._dismiss_open_popups()
        tick()

        app.on_stop()
        Window.remove_widget(root)
    finally:
        if old_db is None:
            os.environ.pop("EXECFUND_MOBILE_DB", None)
        else:
            os.environ["EXECFUND_MOBILE_DB"] = old_db
