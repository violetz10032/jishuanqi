"""P0-2 主体类型提示修正与企业法人按比例分配复核拦截测试。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.distribution import MODE_PROPORTIONAL, MODE_SEQUENTIAL, DistributionRequest
from app.core.interest import LprTable
from app.core.models import DEBTOR_LEGAL_PERSON, DEBTOR_NATURAL, Claim
from app.core.review import LEVEL_ERROR, LEVEL_WARNING
from app.mobile.controller import open_session
from app.rules.engine import RuleSet
from app.service import run_workflow

from helpers import case, claim

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_HINT = "自然人、其他组织：可申请参与分配，普通债权原则上按比例；企业法人（未进入破产）：按查封、扣押、冻结先后受偿。"


def test_p0_2_desktop_hints_corrected():
    """桌面端 main_window.py 与 guide.py 不得再把主体类型提示写反。"""
    main_win = (ROOT / "app" / "ui" / "main_window.py").read_text(encoding="utf-8")
    guide_py = (ROOT / "app" / "ui" / "guide.py").read_text(encoding="utf-8")
    assert EXPECTED_HINT in main_win
    assert EXPECTED_HINT in guide_py
    for bad in ("自然人多为顺序受偿，企业法人适用参与分配", "企业法人适用参与分配，自然人多为顺序受偿"):
        assert bad not in main_win
        assert bad not in guide_py


def test_p0_2_legal_person_proportional_blocks_formal_export(tmp_path):
    """验收：企业法人 + 按比例 → LEVEL_ERROR，不能正式导出。"""
    cases = [
        case(
            cid="c1",
            case_no="（2026）执1号",
            debtor_type=DEBTOR_LEGAL_PERSON,
            measure="2025-01-01",
            claims=[claim(cid="cl1", creditor="甲", principal="50000")],
        ),
        case(
            cid="c2",
            case_no="（2026）执2号",
            debtor_type=DEBTOR_LEGAL_PERSON,
            measure="2025-02-01",
            claims=[claim(cid="cl2", creditor="乙", principal="50000")],
        ),
    ]
    wf_bad = run_workflow(
        cases=cases,
        cutoff=date(2026, 1, 1),
        lpr=LprTable([]),
        rule_set=RuleSet.load(),
        request=DistributionRequest(amount=Decimal("60000"), mode=MODE_PROPORTIONAL),
    )
    errs = [i for i in wf_bad.review.items if i.code == "LEGAL_PERSON_PROPORTIONAL_FORBIDDEN"]
    assert errs and errs[0].level == LEVEL_ERROR
    assert wf_bad.review.passed is False
    assert wf_bad.review.formal_ready is False

    # 企业法人 + 顺序受偿 → 不报错
    wf_ok = run_workflow(
        cases=cases,
        cutoff=date(2026, 1, 1),
        lpr=LprTable([]),
        rule_set=RuleSet.load(),
        request=DistributionRequest(amount=Decimal("60000"), mode=MODE_SEQUENTIAL),
    )
    assert not any(i.code == "LEGAL_PERSON_PROPORTIONAL_FORBIDDEN" for i in wf_ok.review.items)
    assert wf_ok.review.passed is True

    # 移动端控制器同样拦截正式导出
    session = open_session(tmp_path / "p02.db", "P02-Pass-123")
    try:
        mc = session.controller
        c1 = mc.new_case("（2026）执10号", "宏大公司", debtor_type=DEBTOR_LEGAL_PERSON)
        c1.measure_date = date(2025, 1, 1)
        c1.claims.append(Claim(id="cl-m1", creditor="甲", principal=Decimal("50000")))
        mc.save_case(c1)
        mc.new_task(name="企业比例拦截", debtor="宏大公司", cutoff=date(2026, 1, 1), amount="30000")
        mc.attach_cases([c1.id])
        assert mc.compute(date(2026, 1, 1)) is not None
        assert mc.distribute("30000", "0", mode=MODE_PROPORTIONAL) is not None
        assert mc.review_passed() is False
        assert mc.formal_ready() is False
        with pytest.raises(RuntimeError):
            mc.export(tmp_path / "out", draft=False)
    finally:
        session.store.close()


def test_p0_2_mixed_debtor_types_only_warns_per_a2():
    """按用户确认口径 A2：主体类型混合时仅报 LEVEL_WARNING，不按 LEVEL_ERROR 阻断。"""
    cases = [
        case(
            cid="c1",
            case_no="（2026）执1号",
            debtor_type=DEBTOR_LEGAL_PERSON,
            claims=[claim(cid="cl1", creditor="甲", principal="50000")],
        ),
        case(
            cid="c2",
            case_no="（2026）执2号",
            debtor_type=DEBTOR_NATURAL,
            claims=[claim(cid="cl2", creditor="乙", principal="50000")],
        ),
    ]
    wf = run_workflow(
        cases=cases,
        cutoff=date(2026, 1, 1),
        lpr=LprTable([]),
        rule_set=RuleSet.load(),
        request=DistributionRequest(amount=Decimal("60000"), mode=MODE_PROPORTIONAL),
    )
    mixed = [i for i in wf.review.items if i.code == "MIXED_DEBTOR_TYPES"]
    assert mixed and mixed[0].level == LEVEL_WARNING
    assert not any(i.code == "LEGAL_PERSON_PROPORTIONAL_FORBIDDEN" for i in wf.review.items)
    assert wf.review.passed is True
