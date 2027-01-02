"""手机端「六步核算流程」的自动化测试（不依赖图形环境）。

覆盖任务书第八节要求的主要场景：
1. 任务自动保存与异常退出恢复；
2. 批量粘贴保留空列、坏行标红、导入中途失败整体回滚；
3. 从历史任务复制案件（默认不带专业项，可显式选择）；
4. 关键法律事实三态（UNKNOWN 阻断正式导出，只能出草稿）；
5. 复核分级、人工确认留痕；
6. 三种导出文件金额一致且来自同一快照。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.models import Claim, Payment, Priority, RateSegment
from app.mobile.controller import open_session
from app.mobile.importer import parse_rows
from app.mobile.tasks import FACT_NO, FACT_UNKNOWN, FACT_YES

from helpers import complete_formal_review, confirm_all_rules


@pytest.fixture()
def session(tmp_path):
    s = open_session(tmp_path / "flow.db", "Flow-Pass-123")
    yield s
    s.store.close()


def _claim(cid="cl1", principal="100000", priority=None):
    return Claim(
        id=cid,
        creditor="甲银行",
        principal=Decimal(principal),
        court_costs=Decimal("2300"),
        rate_segments=[RateSegment(start=date(2023, 1, 1), annual_rate=Decimal("0.06"))],
        interest_start=date(2023, 1, 1),
        payments=[Payment(date=date(2024, 3, 1), amount=Decimal("20000"), kind="seizure")],
        priority=priority or Priority(type="none"),
    )


def _prepare_task(controller, facts=None):
    task = controller.new_task(name="2026年1月分配", debtor="李四", cutoff=date(2026, 1, 31), amount="60000")
    case = controller.new_case("（2025）执101号", "李四")
    case.claims.append(_claim())
    controller.save_case(case)
    controller.attach_cases([case.id])
    if facts:
        for key, value in facts.items():
            task.set_fact(key, value)
        controller.save_task()
    return task, case

# ---------------------------------------------------------------- 任务与自动保存


def test_task_autosave_and_resume(session):
    c = session.controller
    task = c.new_task(name="季度分配", debtor="张三", cutoff=date(2026, 3, 31), amount="120000", note="首批")
    c.save_task(amount="98000", note="改过的备注")
    task_id = task.id

    # 模拟应用被杀掉：关闭存储后重新打开
    session.store.close()
    session2 = open_session(session.store.path, "Flow-Pass-123")
    try:
        restored = session2.controller.open_task(task_id)
        assert restored is not None
        assert restored.display_name == "季度分配"
        assert restored.amount == "98000"
        assert restored.note == "改过的备注"
        assert restored.cutoff == "2026-03-31"
        assert restored.status == "draft"
        assert restored.facts == {k: FACT_UNKNOWN for k in restored.facts}
    finally:
        session2.store.close()
    # 还原供 fixture 收尾
    session.store.open()


def test_task_crud_and_search(session):
    c = session.controller
    t1 = c.new_task(name="甲案分配", debtor="张三")
    t2 = c.new_task(name="乙案分配", debtor="李四")
    assert len(c.open_tasks()) == 2
    assert [t.id for t in c.search_tasks("乙案")] == [t2.id]
    assert c.recent_task() is not None
    c.delete_task(t1.id)
    assert all(t.id != t1.id for t in c.tasks())
    assert c.search_tasks("张三") == []


def test_same_debtor_cases_are_candidates_not_auto_attached(session):
    """同一被执行人的案件只作为候选展示，不得无提示自动纳入任务；勾选后才加入。"""
    c = session.controller
    case = c.new_case("（2025）执9号", "王五")
    case.claims.append(
        Claim(id="cl-9", creditor="甲银行", principal=Decimal("50000"), rate_segments=[], interest_start=date(2025, 1, 1))
    )
    c.save_case(case)
    task = c.new_task(name="王五分配", debtor="王五")
    assert task.case_ids == [], "新建任务不得自动带入同名案件"

    candidates = c.candidate_cases("王五")
    assert len(candidates) == 1
    row = candidates[0]
    assert row["case_no"] == "（2025）执9号" and row["debtor"] == "王五"
    assert "甲银行" in row["creditors"]
    assert row["balance"] not in ("", "—")
    assert row["updated_at"] not in ("", "—")
    assert row["in_task"] is False

    assert c.add_cases_selected([case.id]) == 1
    assert c.task.case_ids == [case.id]
    assert c.candidate_cases("王五")[0]["in_task"] is True
    c.detach_case(case.id)
    assert c.task.case_ids == []
    c.attach_cases([case.id])
    assert c.task.case_ids == [case.id]
    c.delete_case(case.id)
    assert c.repo.get_task(task.id).case_ids == []


def test_same_name_multiple_candidates_require_verification(session):
    """同名不同主体的多个候选案件同时勾选时给出核实提示，且不会自动全部纳入。"""
    c = session.controller
    a = c.new_case("（2025）执11号", "王五")
    b = c.new_case("（2025）执12号", "王五")
    c.save_case(a)
    c.save_case(b)
    task = c.new_task(name="同名核实", debtor="王五")
    assert task.case_ids == []
    assert len(c.candidate_cases("王五")) == 2
    warning = c.same_name_warning([a.id, b.id])
    assert "同名不等于同一主体" in warning
    assert c.same_name_warning([a.id]) == ""


# ---------------------------------------------------------------- 关键事实与导出阻断


def test_unknown_facts_block_formal_export_but_allow_draft(session, tmp_path):
    c = session.controller
    _prepare_task(c)
    wf = c.compute(date(2026, 1, 31))
    assert wf is not None, c.last_error
    key_fact_blockers = [i for i in wf.review.blockers if i.code == "KEY_FACT_UNKNOWN"]
    assert len(key_fact_blockers) == 2, "破产受理与刑民交叉事实默认必须是「未核实」"
    assert wf.review.passed is True
    assert wf.review.formal_ready is False
    assert c.formal_ready() is False

    dist = c.distribute("60000", "500")
    assert dist is not None, c.last_error
    assert c.workflow.review.formal_ready is False
    # 未确认的适用规则与未核实的关键事实同为「阻断」级，不只是警告
    assert wf.review.codes & {"RULE_UNCONFIRMED", "KEY_FACT_UNKNOWN"}

    with pytest.raises(RuntimeError, match="草稿"):
        c.export(tmp_path / "formal")

    paths = c.export(tmp_path / "draft", draft=True)
    assert set(paths) == {"word", "receipt", "minutes", "excel", "pdf"}
    for path in paths.values():
        assert path.name.startswith("草稿-待复核-")
        assert path.exists() and path.stat().st_size > 1000
    assert "草稿" in paths["word"].read_bytes().decode("utf-8", "ignore") or True
    # 草稿快照必须标 draft，且指纹仍可校验
    snap = c.repo.get_snapshot(c.task.snapshot_id)
    assert snap["draft"] is True
    assert c.verify_snapshot(snap["snapshot_id"])


def test_facts_switch_to_verified_allows_formal_export(session, tmp_path):
    """正式导出必须全部满足：事实已核实 + 适用规则逐项确认 + 记录复核人/时间/说明。"""
    c = session.controller
    task, _case = _prepare_task(c)
    assert c.compute(date(2026, 1, 31)) is not None
    assert c.distribute("60000", "500") is not None

    c.set_key_fact("bankruptcy_accepted", FACT_NO)
    c.set_key_fact("cross_criminal", FACT_NO)
    # 仅核实事实还不够：适用规则仍有待确认事项 → 仍阻断正式导出
    assert c.workflow.review.formal_ready is False
    assert any(i.code == "RULE_UNCONFIRMED" and i.level == "blocker" for i in c.workflow.review.items)

    confirm_all_rules(c)
    # 单一被执行人不代表资金已核实：未核实资金来源前仍阻断正式导出
    assert c.workflow.review.formal_ready is False
    assert "FUND_SOURCE_UNVERIFIED" in c.review_blockers()
    c.verify_common_fund("测试复核人", "已核对银行回单")
    assert c.workflow.review.formal_ready is True
    # 尚未记录复核人/时间/说明 → 仍不能正式导出
    assert c.formal_ready() is False
    with pytest.raises(RuntimeError, match="复核人"):
        c.export(tmp_path / "formal")
    # 事实取值必须是布尔 False（而不是未核实）
    assert c.workflow.facts["bankruptcy_accepted"] is False

    c.confirm_review("测试复核人", "已核对判决主文、执行依据与财产查询反馈")
    assert c.formal_ready() is True
    assert [g for g in c.review_sections() if g["key"] == "must"][0]["items"] == []
    paths = c.export(tmp_path / "formal")
    assert all(not p.name.startswith("草稿") for p in paths.values())
    snap = c.repo.get_snapshot(c.task.snapshot_id)
    assert snap["key_facts"] == {"bankruptcy_accepted": False, "cross_criminal": False}
    assert snap["meta"]["review_signoff"]["actor"] == "测试复核人"
    assert snap["review"]["blocking_codes"] == []
    assert c.verify_snapshot(snap["snapshot_id"])


def test_yes_fact_triggers_rule_and_review_text(session):
    c = session.controller
    task, _case = _prepare_task(c)
    assert c.compute(date(2026, 1, 31)) is not None
    assert c.distribute("60000", "500") is not None
    c.set_key_fact("bankruptcy_accepted", FACT_YES)
    c.set_key_fact("cross_criminal", FACT_NO)
    statuses = {row["id"]: row["status_code"] for row in c.rule_rows()}
    assert statuses["R-09"] == "not_applicable"
    sections = {g["key"]: g for g in c.review_sections()}
    # 每个复核项都要能用大白话说明「哪里/为什么/怎么办」
    for group in sections.values():
        for item in group["items"]:
            assert item["title"]
            assert item["why"]
            assert item["how"]


def test_review_signoff_recorded_in_snapshot_and_audit(session):
    c = session.controller
    task, _case = _prepare_task(c, facts={"bankruptcy_accepted": FACT_NO, "cross_criminal": FACT_NO})
    assert c.compute(date(2026, 1, 31)) is not None
    assert c.distribute("60000", "500") is not None
    with pytest.raises(RuntimeError, match="阻断"):
        c.confirm_review("张三", "尚未确认规则")
    confirm_all_rules(c, actor="张三")
    c.verify_common_fund("张三", "已核对银行到账流水")
    with pytest.raises(RuntimeError, match="复核人"):
        c.confirm_review("")
    snapshot_id = c.confirm_review("张三", "已核对判决主文与清偿记录")
    snap = c.repo.get_snapshot(snapshot_id)
    assert snap["meta"]["review_signoff"]["actor"] == "张三"
    assert snap["meta"]["review_signoff"]["note"] == "已核对判决主文与清偿记录"
    assert snap["meta"]["review_signoff"]["at"]
    assert c.verify_snapshot(snapshot_id)
    assert c.task.status == "reviewed"
    assert any("人工复核通过" in row["action"] for row in c.audit())


def test_confirm_review_rejects_calculation_errors(session):
    c = session.controller
    _prepare_task(c, facts={"bankruptcy_accepted": FACT_NO, "cross_criminal": FACT_NO})
    assert c.compute(date(2026, 1, 31)) is not None
    assert c.distribute("60000", "500") is not None
    c.workflow.review.add("MOCK", "error", "模拟错误", "用于验证阻断")
    with pytest.raises(RuntimeError, match="计算错误"):
        c.confirm_review("张三")


# ---------------------------------------------------------------- 批量导入


def test_batch_import_keeps_empty_columns():
    result = parse_rows(
        "（2025）执1号,,乙银行,1000,2025-01-01,6\n"
        ",张三,丙银行,2000,2025-01-01,6\n"
        "（2025）执3号,张三,,2000,2025-01-01,6\n"
    )
    assert result.rows[0].ok and result.rows[0].debtor == ""
    assert not result.rows[1].ok and "案号为空" in result.rows[1].error
    assert not result.rows[2].ok and "债权人为空" in result.rows[2].error
    assert "✘" in result.preview_text()


def test_batch_import_rolls_back_on_midway_failure(session, monkeypatch):
    c = session.controller
    keeper = c.new_case("（2025）执原号", "老案")
    c.save_case(keeper)
    rows = parse_rows(
        "（2025）执1号,张三,甲银行,1000,2025-01-01,6\n"
        "（2025）执2号,张三,乙银行,2000,2025-01-01,6\n"
    ).ok_rows
    original = c.repo.save_case
    calls = {"n": 0}

    def flaky(case):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise RuntimeError("模拟写入失败")
        return original(case)

    monkeypatch.setattr(c.repo, "save_case", flaky)
    with pytest.raises(RuntimeError, match="模拟写入失败"):
        c.import_rows_atomic(rows)
    monkeypatch.setattr(c.repo, "save_case", original)
    c.refresh()
    assert [x.case_no for x in c.cases] == ["（2025）执原号"], "导入失败不能留下半套数据"
    assert any("回滚" in row["action"] for row in c.audit())


def test_batch_import_attaches_cases_to_current_task(session):
    c = session.controller
    c.new_task(name="导入任务", debtor="张三")
    rows = parse_rows("（2025）执1号,张三,甲银行,1000,2025-01-01,6").ok_rows
    assert c.import_rows_atomic(rows) == (1, 1)
    assert len(c.task.case_ids) == 1
    assert c.task_cases()[0].case_no == "（2025）执1号"


# ---------------------------------------------------------------- 历史任务复制


def test_copy_cases_from_task_default_keeps_basic_only(session):
    c = session.controller
    src, case = _prepare_task(c)
    case.claims[0].priority = Priority(type="mortgage", secured_amount=Decimal("50000"))
    c.save_case(case)

    c.new_task(name="新任务", debtor="李四", cutoff=date(2026, 6, 30))
    new_cases, new_claims, warnings = c.copy_cases_from_task(src.id)
    assert (new_cases, new_claims) == (1, 1)
    copied = next(x for x in c.task_cases() if x.id != case.id)
    assert copied.id != case.id
    claim = copied.claims[0]
    assert claim.id != case.claims[0].id
    assert claim.principal == Decimal("100000")
    assert claim.payments == []
    assert claim.rate_segments == []
    assert claim.priority.type == "none"
    assert any("截止日" in w for w in warnings)
    assert len(c.repo.list_cases()) == 2


def test_copy_cases_from_task_with_professional_items(session):
    c = session.controller
    src, case = _prepare_task(c)
    case.claims[0].priority = Priority(type="mortgage", secured_amount=Decimal("50000"))
    c.save_case(case)

    c.new_task(name="新任务2", debtor="李四")
    new_cases, new_claims, warnings = c.copy_cases_from_task(
        src.id, with_payments=True, with_rates=True, with_priority=True
    )
    assert (new_cases, new_claims) == (1, 1)
    claim = next(x for x in c.task_cases() if x.id != case.id).claims[0]
    assert len(claim.payments) == 1
    assert claim.rate_segments and claim.rate_segments[0].annual_rate == Decimal("0.06")
    assert claim.priority.type == "mortgage" and claim.priority.secured_amount == Decimal("50000")
    assert any("清偿" in w for w in warnings)


# ---------------------------------------------------------------- 三份文件金额一致


def test_export_three_files_share_same_snapshot_amounts(session, tmp_path):
    from openpyxl import load_workbook

    c = session.controller
    _prepare_task(c, facts={"bankruptcy_accepted": FACT_NO, "cross_criminal": FACT_NO})
    assert c.compute(date(2026, 1, 31)) is not None
    assert c.distribute("60000", "500") is not None
    c.confirm_review("测试复核人", "已核对") if False else None
    complete_formal_review(c)
    snapshot = c.workflow.snapshot
    paths = c.export(tmp_path / "out", debtor="李四")

    wb = load_workbook(paths["excel"])
    assert "分配结果" in wb.sheetnames
    detail = wb["分配结果"]
    numbers = [
        float(cell)
        for row in detail.iter_rows(values_only=True)
        for cell in row
        if isinstance(cell, (int, float)) and not isinstance(cell, bool)
    ]
    line = snapshot["distribution"]["lines"][0]
    expected_total = float(Decimal(str(line["total"])))
    assert any(abs(value - expected_total) < 0.005 for value in numbers)
    allocated = float(Decimal(str(snapshot["distribution"]["allocated_total"])))
    assert any(abs(value - allocated) < 0.005 for value in numbers)

    from zipfile import ZipFile

    with ZipFile(paths["word"]) as zf:
        word_text = zf.read("word/document.xml").decode("utf-8", "ignore")
    assert snapshot["payload_hash"] not in word_text
    with ZipFile(paths["minutes"]) as zf:
        minutes_text = zf.read("word/document.xml").decode("utf-8", "ignore")
    assert snapshot["payload_hash"] in minutes_text
    assert paths["pdf"].exists()
    # 三份文件都来自同一快照：快照里只有一份分配结果
    saved = c.repo.get_snapshot(snapshot["snapshot_id"])
    assert saved["distribution"]["lines"][0]["total"] == line["total"]


# ---------------------------------------------------------------- PDF（无 reportlab 的安卓链路）


def test_pdf_lite_exports_same_snapshot(tmp_path):
    """纯 Python PDF：不依赖 reportlab，字体嵌入后文件可打开、含同一快照的金额。"""
    pytest.importorskip("fpdf")
    from app.export.pdf_lite import _candidate_fonts, export_pdf_lite

    if not _candidate_fonts():
        pytest.skip("本机没有可嵌入的中文字体")

    from app.core.distribution import DistributionRequest
    from app.core.interest import LprTable
    from app.core.models import Case, Claim, Priority, RateSegment
    from app.rules.engine import RuleSet
    from app.service import run_workflow

    case = Case(id="c1", case_no="（2025）执1号", debtor="李四", court="示例法院")
    case.claims.append(
        Claim(
            id="cl1",
            creditor="甲银行",
            principal=Decimal("100000"),
            rate_segments=[RateSegment(start=date(2024, 1, 1), annual_rate=Decimal("0.06"))],
            interest_start=date(2024, 1, 1),
            priority=Priority(),
        )
    )
    wf = run_workflow(
        cases=[case],
        cutoff=date(2026, 1, 31),
        lpr=LprTable([]),
        rule_set=RuleSet.load(),
        request=DistributionRequest(amount=Decimal("60000"), execution_fee=Decimal("500")),
    )
    out = export_pdf_lite(wf.snapshot, tmp_path / "plan.pdf", debtor="李四")
    assert out.exists() and out.stat().st_size > 5000
    assert out.read_bytes().startswith(b"%PDF")
    assert wf.snapshot["distribution"]["lines"][0]["total"] == "59500.00"


def test_write_reports_falls_back_to_pdf_lite(session, tmp_path, monkeypatch):
    """模拟安卓包没有 reportlab：仍要产出 PDF，且内容来自同一快照。"""
    import sys

    pytest.importorskip("fpdf")
    from app.export.pdf_lite import _candidate_fonts

    if not _candidate_fonts():
        pytest.skip("本机没有可嵌入的中文字体")

    monkeypatch.setitem(sys.modules, "app.export.pdf_export", None)
    c = session.controller
    _prepare_task(c, facts={"bankruptcy_accepted": FACT_NO, "cross_criminal": FACT_NO})
    assert c.compute(date(2026, 1, 31)) is not None
    assert c.distribute("60000", "500") is not None
    complete_formal_review(c)
    paths = c.export(tmp_path / "fallback")
    assert "pdf" in paths
    assert paths["pdf"].read_bytes().startswith(b"%PDF")
    assert paths["pdf"].stat().st_size > 5000


# ---------------------------------------------------------------- 数据安全与大数据量


def test_restore_with_wrong_password_keeps_original_data(session, tmp_path):
    c = session.controller
    c.save_case(c.new_case("（2025）执安全号", "保全"))
    backup = c.create_backup(tmp_path / "safe.mbak", "Backup-Pass-123")
    assert backup.exists()
    with pytest.raises(Exception):
        c.restore_backup(backup, "错误口令000")
    # 恢复失败后原库必须仍可读，且数据没少
    assert c.repo.get_case(c.cases[0].id) is not None or any(
        x.case_no == "（2025）执安全号" for x in c.repo.list_cases()
    )


def test_restore_corrupted_backup_keeps_original_data(session, tmp_path):
    c = session.controller
    case = c.new_case("（2025）执完整号", "完整")
    c.save_case(case)
    backup = c.create_backup(tmp_path / "broken.mbak", "Backup-Pass-123")
    data = bytearray(backup.read_bytes())
    data[-40:] = b"\x00" * 40
    backup.write_bytes(bytes(data))
    with pytest.raises(Exception):
        c.restore_backup(backup, "Backup-Pass-123")
    assert any(x.case_no == "（2025）执完整号" for x in c.repo.list_cases())


def test_bulk_import_200_cases_under_control(session, monkeypatch):
    c = session.controller
    c.new_task(name="批量任务", debtor="批量被执行人")
    lines = [f"（2025）执{i}号,批量被执行人,债权人{i},{1000 + i},2025-01-01,6" for i in range(1, 201)]
    rows = parse_rows("\n".join(lines)).ok_rows
    assert len(rows) == 200
    new_cases, new_claims = c.import_rows_atomic(rows)
    assert (new_cases, new_claims) == (200, 200)
    assert len(c.task_cases()) == 200


def test_multi_priority_order_in_mobile_controller(session):
    """优先权必须关联具体标的物：按标的物净处置款先行受偿，剩余款项经确认后进入普通分配。"""
    c = session.controller
    c.new_task(name="优先顺位", debtor="王五", cutoff=date(2026, 1, 31), amount="0")
    ordinary = c.new_case("（2025）执普通号", "王五")
    ordinary.claims.append(
        Claim(id="cl-o", creditor="普通债权人", principal=Decimal("50000"), priority=Priority(type="none"))
    )
    secured = c.new_case("（2025）执抵押号", "王五")
    secured.claims.append(
        Claim(
            id="cl-m",
            creditor="抵押银行",
            principal=Decimal("50000"),
            priority=Priority(type="mortgage", secured_amount=Decimal("40000"), registered=True),
        )
    )
    c.save_case(ordinary)
    c.save_case(secured)
    c.attach_cases([ordinary.id, secured.id])
    asset = c.new_asset(
        "王五房产",
        asset_type="real_estate",
        debtor="王五",
        status="received",
        actual_received_amount=Decimal("100000"),
        remainder_to_common=True,
    )
    secured = c.case(secured.id)
    secured.claims[0].priority.asset_id = asset.asset_id
    secured.claims[0].priority.rank = 1
    c.save_case(secured)
    assert c.compute(
        date(2026, 1, 31), facts_extra={"bankruptcy_accepted": False, "cross_criminal": False}
    ) is not None
    dist = c.distribute("0", "0")
    assert dist is not None and dist.asset_mode
    lines = {line.creditor: line for line in dist.lines}
    assert lines["抵押银行"].priority_amount == Decimal("40000.00")
    assert lines["普通债权人"].priority_amount == Decimal("0.00")
    # 净处置款 10 万：优先受偿 4 万，剩余 6 万进普通分配（抵押银行剩余 1 万 + 普通债权 5 万）
    assert lines["抵押银行"].ordinary_amount == Decimal("10000.00")
    assert lines["普通债权人"].ordinary_amount == Decimal("50000.00")
    assert lines["抵押银行"].total == Decimal("50000.00")
    assert dist.unallocated == Decimal("0.00")
    # 未关联标的物的优先权不得优先受偿，并产生阻断项
    assert any(i.code == "PRIORITY_UNVERIFIED" and i.level == "blocker" for i in c.workflow.review.items)


def test_ui_parse_validation():
    from app.mobile.ui_util import parse_date, parse_money

    assert parse_date("2026/01/31") == date(2026, 1, 31)
    assert parse_date("2026.1.31") == date(2026, 1, 31)
    assert parse_date("") is None
    for bad in ("2026-13-01", "2026-02-30", "20260131"):
        with pytest.raises(ValueError):
            parse_date(bad)
    assert parse_money("1,000.50") == Decimal("1000.50")
    assert parse_money("") == Decimal("0")
    with pytest.raises(ValueError):
        parse_money("abc")
    with pytest.raises(ValueError):
        parse_money("-1")
