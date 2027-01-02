"""第二阶段端到端测试：复核阻断、草稿显著标记、同源导出、快照不可变、历史复制留痕、重复导入、SAF 备份上限。

对应任务书第九节测试要求：
9. UNKNOWN 法律事实阻断正式导出
10. 适用规则未确认阻断正式导出
11. 优先权限额未知阻断正式导出
12. 历史任务复制及来源留痕
13. 重复导入不产生重复债权
14. SAF 超大备份文件处理
15. Word、Excel、PDF 同源快照一致性
16. 旧快照不可被后续任务修改覆盖
"""

from __future__ import annotations

import copy
from datetime import date
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.core.models import AssetExpense, Claim, LiabilityRelation, Payment, Priority, RateSegment
from app.export.snapshot import validate_consistency
from app.mobile import file_picker
from app.mobile.controller import open_session
from app.mobile.importer import mark_duplicates, parse_rows
from app.mobile.store import MAX_BACKUP_BYTES, EncryptedStore, VaultError
from helpers import complete_formal_review, confirm_all_rules


@pytest.fixture()
def session(tmp_path):
    s = open_session(tmp_path / "flow2.db", "Flow2-Pass-123")
    yield s
    s.store.close()


def _asset_task(c):
    """建一个「单被执行人 + 两案 + 一处房产抵押」的任务（尚未核对）。"""
    task = c.new_task(name="多标的物任务", debtor="张三", cutoff=date(2026, 1, 31), amount="1")
    secured = c.new_case("（2026）执1号", "张三")
    secured.claims.append(
        Claim(
            id="cl-m",
            creditor="抵押银行",
            principal=Decimal("400000"),
            priority=Priority(
                type="mortgage", secured_amount=Decimal("350000"), rank=1, registered=True,
                registration_date=date(2024, 1, 1), scope="全部本息", asset_id="",
            ),
        )
    )
    ordinary = c.new_case("（2026）执2号", "张三")
    ordinary.claims.append(Claim(id="cl-o", creditor="普通债权人", principal=Decimal("100000")))
    c.save_case(secured)
    c.save_case(ordinary)
    c.attach_cases([secured.id, ordinary.id])
    asset = c.new_asset(
        "测试房产",
        asset_type="real_estate",
        debtor="张三",
        status="received",
        disposal_amount=Decimal("520000"),
        actual_received_amount=Decimal("505000"),
        expense_items=[AssetExpense(name="评估费", amount=Decimal("5000")).to_dict()],
        remainder_to_common=True,
    )
    secured = c.case(secured.id)
    secured.claims[0].priority.asset_id = asset.asset_id
    c.save_case(secured)
    return task, secured, ordinary, asset


def _run_dist(c):
    assert c.compute(date(2026, 1, 31)) is not None, c.last_error
    dist = c.distribute("1", "0")
    assert dist is not None, c.last_error
    return c.workflow, dist


# ---------------------------------------------------------------- 9/10/11 阻断与草稿标记


def test_unknown_facts_rules_priorities_assets_block_formal_but_draft_marked(session, tmp_path):
    c = session.controller
    _task, secured, _ordinary, asset = _asset_task(c)
    wf, dist = _run_dist(c)
    codes = {i.code for i in wf.review.blockers}
    assert {"KEY_FACT_UNKNOWN", "RULE_UNCONFIRMED", "PRIORITY_UNVERIFIED", "ASSET_UNVERIFIED"} <= codes
    assert c.formal_ready() is False
    with pytest.raises(RuntimeError, match="阻断"):
        c.export(tmp_path / "formal")
    # 计算错误才完全禁止导出；这里没有错误，允许草稿
    assert wf.review.passed and wf.review.errors == []

    paths = c.export(tmp_path / "draft", draft=True)
    assert set(paths) == {"word", "receipt", "minutes", "excel", "pdf"}
    for p in paths.values():
        assert p.name.startswith("草稿-待复核-"), p.name
        assert p.exists() and p.stat().st_size > 2000

    # Word：正文首页 + 页眉都有草稿标记
    with ZipFile(paths["word"]) as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8")
        header_xml = zf.read("word/header1.xml").decode("utf-8")
    assert "草稿／待复核" in doc_xml and "不得作为正式分配方案" in doc_xml
    assert "草稿／待复核" in header_xml

    # Excel：基本信息状态行 + 页眉标记
    from openpyxl import load_workbook

    wb = load_workbook(paths["excel"])
    info_values = [str(row[1]) for row in wb["基本信息"].iter_rows(values_only=True) if row and row[1] is not None]
    assert any("草稿／待复核" in v for v in info_values)
    assert "草稿／待复核" in wb["基本信息"].oddHeader.center.text
    assert "草稿／待复核" in wb["分配结果"].oddHeader.center.text

    # PDF：实际解析首页文本，草稿标记与金额均存在
    pypdf = pytest.importorskip("pypdf")
    reader = pypdf.PdfReader(str(paths["pdf"]))
    first_text = "".join(page.extract_text() or "" for page in reader.pages)
    assert "草稿" in first_text and "待复核" in first_text
    assert "不得作为正式分配方案" in first_text
    assert "500,000.00" in first_text, "PDF 正文应含同一快照的可分配金额"


def test_docx_lite_draft_header_and_consistency(session, tmp_path, monkeypatch):
    """模拟缺少 python-docx 的安卓环境：docx_lite 也必须在页眉标记草稿，且内部留痕与当事人版分离。"""
    from app.export import docx_lite, word_export
    from app.service import write_reports

    c = session.controller
    _asset_task(c)
    _run_dist(c)
    snapshot = copy.deepcopy(c.workflow.snapshot)
    snapshot["draft"] = True
    snapshot["meta"] = {**snapshot["meta"], "draft": True}
    from app.export.snapshot import compute_payload_hash

    snapshot["payload_hash"] = compute_payload_hash({k: v for k, v in snapshot.items() if k != "payload_hash"})
    monkeypatch.setattr(word_export, "DOCX_AVAILABLE", False)
    paths = write_reports(snapshot, tmp_path / "lite", debtor="张三", prefix="草稿-待复核-")
    with ZipFile(paths["word"]) as zf:
        assert "word/header1.xml" in zf.namelist()
        assert "word/footer1.xml" in zf.namelist()
        assert "草稿／待复核" in zf.read("word/header1.xml").decode("utf-8")
        assert "word/_rels/document.xml.rels" in zf.namelist()
        doc_xml = zf.read("word/document.xml").decode("utf-8")
        assert "headerReference" in doc_xml
        assert snapshot["payload_hash"] not in doc_xml
    with ZipFile(paths["minutes"]) as zf:
        m_xml = zf.read("word/document.xml").decode("utf-8")
        assert snapshot["payload_hash"] in m_xml


def test_priority_cap_missing_blocks_formal_export(session):
    c = session.controller
    _task, secured, _ordinary, asset = _asset_task(c)
    secured = c.case(secured.id)
    secured.claims[0].priority.secured_amount = None
    c.save_case(secured)
    wf, _dist = _run_dist(c)
    assert any(i.code == "PRIORITY_NO_CAP" and i.level == "blocker" for i in wf.review.items)
    # 即使其余全部完成，只要限额未知仍然阻断
    c.set_key_fact("bankruptcy_accepted", "no")
    c.set_key_fact("cross_criminal", "no")
    confirm_all_rules(c)
    with pytest.raises(RuntimeError):
        c.confirm_review("复核人甲", "尝试在限额未知时复核")
    with pytest.raises(ValueError, match="限额"):
        c.verify_priority(secured.id, 0, "复核人甲")


def test_priority_without_asset_link_blocks_and_is_not_paid(session):
    c = session.controller
    task = c.new_task(name="未关联标的物", debtor="王五", cutoff=date(2026, 1, 31), amount="100000")
    case = c.new_case("（2026）执9号", "王五")
    case.claims.append(
        Claim(id="cl-x", creditor="抵押权人", principal=Decimal("80000"),
              priority=Priority(type="mortgage", secured_amount=Decimal("50000"), subject="某房产", rank=1, registered=True))
    )
    c.save_case(case)
    c.attach_cases([case.id])
    _wf, dist = _run_dist(c)
    # 没有录入任何标的物 → 保持单池路径计算，但优先权因未关联标的物不得优先受偿；正式导出被阻断
    assert all(l.priority_amount == Decimal("0.00") for l in dist.lines)
    assert any(i.code == "PRIORITY_ASSET_MISSING" and i.level == "blocker" for i in c.workflow.review.items)


def test_rule_confirmation_records_actor_time_item_and_note(session):
    c = session.controller
    _asset_task(c)
    _run_dist(c)
    with pytest.raises(ValueError, match="确认人"):
        c.confirm("R-01", "确认被执行人确无其他财产足以清偿全部债权", True)
    tasks = [t for t in c.rule_tasks() if t["status"] == "applicable"]
    assert tasks, "应存在待确认的适用规则"
    rule_id = tasks[0]["rule_id"]
    item = next(it["item"] for it in tasks[0]["items"] if not it["confirmed"])
    c.confirm(rule_id, item, True, actor="张法官", note="已核对财产查询反馈与执行笔录")
    records = c.confirmation_records()
    hit = [r for r in records if r["rule_id"] == rule_id and r["item"] == item]
    assert hit and hit[0]["actor"] == "张法官" and hit[0]["confirmed_at"] and hit[0]["note"] == "已核对财产查询反馈与执行笔录"
    assert any("张法官" in row["detail"] for row in c.audit() if row["action"] == "规则事项确认")


def test_verification_cannot_bypass_missing_information(session):
    c = session.controller
    _task, secured, _ordinary, asset = _asset_task(c)
    _run_dist(c)
    secured = c.case(secured.id)
    # 标的物剩余款项归属未确认、实到账未填 → 拒绝「确认已核对」
    c.set_asset_remainder(asset.asset_id, None)
    with pytest.raises(ValueError, match="剩余款项"):
        c.verify_asset(asset.asset_id, "核对人")
    c.set_asset_remainder(asset.asset_id, True)
    asset = c.asset(asset.asset_id)
    asset.actual_received_amount = None
    c.save_asset(asset)
    with pytest.raises(ValueError, match="实际到账"):
        c.verify_asset(asset.asset_id, "核对人")
    # 恢复后可以核对
    asset.actual_received_amount = Decimal("505000")
    c.save_asset(asset)
    verified = c.verify_asset(asset.asset_id, "核对人", "核对到账回单")
    assert verified.verified and verified.verification["actor"] == "核对人" and verified.verification["at"]

    # 优先权：缺顺位 / 缺登记状态时拒绝确认
    p = c.case(secured.id).claims[0].priority
    p.rank = None
    c.save_case(c.case(secured.id))
    with pytest.raises(ValueError, match="顺位"):
        c.verify_priority(secured.id, 0, "核对人")
    p = c.case(secured.id).claims[0].priority
    p.rank = 1
    p.registered = None
    c.save_case(c.case(secured.id))
    with pytest.raises(ValueError, match="登记"):
        c.verify_priority(secured.id, 0, "核对人")
    p = c.case(secured.id).claims[0].priority
    p.registered = True
    c.save_case(c.case(secured.id))
    assert c.verify_priority(secured.id, 0, "核对人", "核对登记簿").verified is True

    # 修改优先权事实后，controller 自动清除旧的核对痕迹
    changed = c.case(secured.id).claims[0]
    new_priority = Priority.from_dict(changed.priority.to_dict())
    new_priority.secured_amount = Decimal("360000")
    new_claim = Claim.from_dict(changed.to_dict())
    new_claim.priority = new_priority
    c.replace_claim(c.case(secured.id), 0, new_claim)
    assert c.case(secured.id).claims[0].priority.verified is False


# ---------------------------------------------------------------- 15/16 同源导出与快照不可变


def _complete_all(c):
    """完成正式复核前的全部人工动作（事实、标的物核对、优先权核对、规则确认、签署）。"""
    c.set_key_fact("bankruptcy_accepted", "no")
    c.set_key_fact("cross_criminal", "no")
    for a in c.task_assets():
        c.verify_asset(a.asset_id, "核对人甲", "核对到账")
    for case in c.task_cases():
        for idx, claim in enumerate(case.claims):
            if not claim.priority.is_none:
                c.verify_priority(case.id, idx, "核对人甲", "核对登记与顺位")
    if c.needs_common_fund_verification():
        c.verify_common_fund("核对人甲", "已核对普通到账回单")
    confirm_all_rules(c, actor="核对人甲")
    return c.confirm_review("复核人乙", "已核对判决主文、抵押登记与到账凭证")


def test_formal_export_three_files_same_snapshot_and_amounts(session, tmp_path):
    c = session.controller
    _asset_task(c)
    _run_dist(c)
    snapshot_id = _complete_all(c)
    assert c.formal_ready() is True
    snap = c.workflow.snapshot
    assert snapshot_id == snap["snapshot_id"]
    assert validate_consistency(snap) == []
    paths = c.export(tmp_path / "formal", debtor="张三")
    assert all(not p.name.startswith("草稿") for p in paths.values())

    # 同一快照 + 内部/正式分离：当事人正式版 Word/PDF 不含内部快照指纹或软件调试信息；内部存档笔录与 Excel 保留快照编号与指纹
    with ZipFile(paths["word"]) as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8")
        header_xml = zf.read("word/header1.xml").decode("utf-8")
    assert snap["snapshot_id"] not in doc_xml and snap["payload_hash"] not in doc_xml
    assert "草稿" not in header_xml

    with ZipFile(paths["minutes"]) as zf:
        min_xml = zf.read("word/document.xml").decode("utf-8")
    assert snap["snapshot_id"] in min_xml and snap["payload_hash"] in min_xml

    from openpyxl import load_workbook

    wb = load_workbook(paths["excel"])
    info = {row[0]: row[1] for row in wb["基本信息"].iter_rows(values_only=True) if row and row[0]}
    assert info["快照编号"] == snap["snapshot_id"] and info["快照指纹"] == snap["payload_hash"]
    sheet = wb["分配结果"]
    values = [c for row in sheet.iter_rows(values_only=True) for c in row if isinstance(c, (int, float))]
    allocated = float(Decimal(snap["distribution"]["allocated_total"]))
    assert any(abs(v - allocated) < 0.005 for v in values)
    for line in snap["distribution"]["asset_results"]:
        pass
    # 新增工作表齐全
    for name in ("执行款总表", "执行标的物明细", "优先权明细", "余额校验"):
        assert name in wb.sheetnames
    checks = [row[4] for row in wb["余额校验"].iter_rows(min_row=2, values_only=True) if row and row[0]]
    assert checks and all(v == "一致" for v in checks)

    pypdf = pytest.importorskip("pypdf")
    reader = pypdf.PdfReader(str(paths["pdf"]))
    assert snap["snapshot_id"] not in (reader.metadata.subject or "")
    pdf_text = "".join(page.extract_text() or "" for page in reader.pages)
    assert "草稿" not in pdf_text
    assert snap["snapshot_id"] not in pdf_text and snap["payload_hash"] not in pdf_text
    for line in snap["distribution"]["lines"]:
        total = line["total"]
        # 金额格式 1,000.00 形式出现在 PDF 正文
        whole, _, cents = total.partition(".")
        assert f"{int(whole):,}.{cents}" in pdf_text, total
    # Word 正文（段落 + 表格单元格）同样含各债权分配额
    from docx import Document

    document = Document(str(paths["word"]))
    word_parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            word_parts.extend(cell.text for cell in row.cells)
    word_text = "\n".join(word_parts)
    for line in snap["distribution"]["lines"]:
        whole, _, cents = line["total"].partition(".")
        assert f"{int(whole):,}.{cents}" in word_text, line["total"]
        assert f"{int(whole):,}.{cents}" in pdf_text, "PDF 与 Word 同一快照的逐笔金额必须一致"
    alloc = Decimal(snap["distribution"]["allocated_total"])
    alloc_text = f"{int(alloc):,}.{snap['distribution']['allocated_total'].partition('.')[2]}"
    assert alloc_text in word_text and alloc_text in pdf_text


def test_old_snapshot_not_overwritten_or_upgraded_after_task_changes(session, tmp_path):
    c = session.controller
    _asset_task(c)
    _run_dist(c)
    snapshot_id = _complete_all(c)
    paths = c.export(tmp_path / "formal", debtor="张三")
    old = copy.deepcopy(c.repo.get_snapshot(snapshot_id))
    assert old["id"] if "id" in old else old["snapshot_id"] == snapshot_id
    assert old["review"]["formal_ready"] is True
    assert old["meta"]["review_signoff"]["actor"] == "复核人乙"
    old_hash = old["payload_hash"]

    # 修改任务数据（新增到账、改金额）→ 旧签署失效、任务退回待复核，但旧快照原样保留
    case = c.task_cases()[0]
    case.claims[0].principal = Decimal("450000")
    c.save_case(case)
    c.save_task(amount="99999")
    assert c.signoff is None and c.formal_ready() is False
    assert c.task.status != "reviewed" and c.task.status != "exported"
    with pytest.raises(RuntimeError, match="阻断|复核人"):
        c.export(tmp_path / "formal2")

    kept = c.repo.get_snapshot(snapshot_id)
    assert kept["payload_hash"] == old_hash
    assert kept["meta"]["review_signoff"] == old["meta"]["review_signoff"]
    assert c.verify_snapshot(snapshot_id) is True
    assert kept == old, "旧快照不得被后续任务修改覆盖"

    # 重新核算会产生新的快照（指纹不同），且初始不带复核签署
    wf, _dist = _run_dist(c)
    assert wf.snapshot["snapshot_id"] != snapshot_id
    assert (wf.snapshot.get("meta") or {}).get("review_signoff") is None
    assert c.formal_ready() is False, "新核算未重新签署，不得沿用旧复核状态"
    # 已落库的旧快照仍存在且可校验
    assert c.repo.get_snapshot(snapshot_id)["payload_hash"] == old_hash
    assert Path(paths["word"]).exists()


def test_tampered_snapshot_fails_export(session, tmp_path):
    c = session.controller
    _asset_task(c)
    wf, _dist = _run_dist(c)
    bad = copy.deepcopy(wf.snapshot)
    bad["distribution"]["allocated_total"] = "999999.00"
    problems = validate_consistency(bad)
    assert problems and any("指纹" in p for p in problems)
    from app.export.excel_export import export_excel

    with pytest.raises(ValueError, match="一致性"):
        export_excel(bad, tmp_path / "bad.xlsx")


# ---------------------------------------------------------------- 12 历史任务复制与来源留痕


def test_history_copy_provenance_and_asset_remap(session):
    c = session.controller
    src_task, secured, _ordinary, asset = _asset_task(c)
    _run_dist(c)
    _complete_all(c)
    src_snapshot = c.task.snapshot_id
    assert src_snapshot

    c.new_task(name="新任务", debtor="张三", cutoff=date(2026, 6, 30), amount="0")
    new_cases, new_claims, warnings = c.copy_cases_from_task(src_task.id)
    assert (new_cases, new_claims) == (2, 2)
    copied = [x for x in c.task_cases() if x.id not in (secured.id,)]
    assert len(copied) == 2
    for case in copied:
        assert case.copied_from_task_id == src_task.id
        assert case.copied_at
        assert case.copied_from_version.startswith(src_task.updated_at)
        assert case.id != secured.id
    assert any("旧数据是否需要更新" in w for w in warnings)
    copied_m = next(x for x in copied if x.claims[0].creditor == "抵押银行")
    assert copied_m.claims[0].id != "cl-m"
    assert copied_m.claims[0].priority.is_none, "默认不复制优先权"
    assert c.task_assets() == [], "默认不复制标的物"

    # 全部勾选复制：标的物生成新 ID 并重新关联，核对状态不沿用
    first_ids = {x.id for x in copied}
    c2_cases, _, warnings2 = c.copy_cases_from_task(
        src_task.id, with_payments=True, with_rates=True, with_priority=True, with_assets=True, with_liabilities=True
    )
    assert c2_cases == 2
    new_assets = c.task_assets()
    assert len(new_assets) == 1 and new_assets[0].asset_id != asset.asset_id
    assert new_assets[0].verified is False
    copied_m2 = next(x for x in c.task_cases() if x.id not in first_ids and x.claims[0].creditor == "抵押银行")
    assert copied_m2.claims[0].priority.type == "mortgage"
    assert copied_m2.claims[0].priority.asset_id == new_assets[0].asset_id
    assert copied_m2.claims[0].priority.verified is False
    assert any("重新核对" in w for w in warnings2)

    # 原始任务、案件与标的物未被修改
    origin = c.case(secured.id)
    assert origin.claims[0].principal == Decimal("400000")
    assert origin.claims[0].priority.asset_id == asset.asset_id
    assert c.repo.get_asset(asset.asset_id).verified is True
    src_now = c.repo.get_task(src_task.id)
    assert src_now.case_ids == [secured.id, _ordinary.id]
    assert c.repo.get_snapshot(src_snapshot)["snapshot_id"] == src_snapshot


# ---------------------------------------------------------------- 13 重复导入


def _case_claims(c, case_no=None):
    out = {}
    for case in c.repo.list_cases():
        if case_no and case.case_no != case_no:
            continue
        out[case.case_no] = [(cl.creditor, str(cl.principal)) for cl in case.claims]
    return out


def test_duplicate_import_rows_do_not_create_duplicate_claims(session):
    c = session.controller
    c.new_task(name="重复导入", debtor="张三", cutoff=date(2026, 1, 31), amount="0")
    text = (
        "（2026）执1号,张三,甲银行,1000,2025-01-01,6\n"
        "（2026）执1号,张三,甲银行,1000,2025-01-01,6\n"   # 同一批内完全重复
        "（2026）执1号,张三,乙银行,2000,2025-01-01,6\n"
    )
    parsed = parse_rows(text)
    assert len(parsed.rows) == 3, "解析阶段只做格式校验，尚未与库比对"
    result = c.import_rows_atomic(parsed.rows)
    assert result == (1, 2), "同一批内重复行应被跳过"
    assert _case_claims(c, "（2026）执1号")["（2026）执1号"] == [("甲银行", "1000"), ("乙银行", "2000")]

    # 再次粘贴同一内容：全部识别为重复，不新增任何债权
    again = parse_rows(text)
    parsed_again = again.rows
    assert mark_duplicates(parsed_again, c.repo.list_cases()) == 3
    assert all(r.duplicate for r in parsed_again)
    assert "重复跳过" in again.preview_text()
    result2 = c.import_rows_atomic(parse_rows(text).rows)
    assert result2 == (0, 0)
    assert len(c.repo.list_cases()) == 1
    assert len(c.repo.list_cases()[0].claims) == 2


def test_duplicate_preview_and_same_batch_detection():
    parsed = parse_rows(
        "（2026）执1号,张三,甲银行,1000,2025-01-01,6\n"
        "（2026）执1号,张三,甲银行,1000,2025-01-01,6\n"
    )
    assert len(parsed.rows) == 2
    assert mark_duplicates(parsed.rows, []) == 1
    assert parsed.rows[1].duplicate and "本次粘贴" in parsed.rows[1].duplicate_reason
    assert len(parsed.ok_rows) == 1
    assert "重复跳过" in parsed.preview_text()


# ---------------------------------------------------------------- 14 SAF 备份上限 / 流式 / 清理


def test_temp_import_names_are_unique_and_cleaned(tmp_path):
    a = file_picker._temp_copy_name("../../etc/执行款备份 1.mbak")
    b = file_picker._temp_copy_name("../../etc/执行款备份 1.mbak")
    assert a != b
    for p in (a, b):
        assert p.name.startswith("execfund-import-") and p.name.endswith(".mbak")
        assert ".." not in p.name and "/" not in p.name and "\\" not in p.name
    a.write_bytes(b"x")
    file_picker.cleanup_temp(a)
    assert not a.exists()
    # 非本应用前缀的文件不会被误删
    keep = tmp_path / "user-file.mbak"
    keep.write_bytes(b"data")
    file_picker.cleanup_temp(keep)
    assert keep.exists()


def test_oversized_backup_is_rejected_before_reading(tmp_path):
    big = tmp_path / "huge.mbak"
    with big.open("wb") as fh:
        fh.truncate(MAX_BACKUP_BYTES + 1)  # 稀疏文件，不实际占用磁盘

    with pytest.raises(OSError, match="大小上限"):
        file_picker.check_backup_header(big)
    with pytest.raises(VaultError, match="大小上限"):
        EncryptedStore.inspect_backup_file(big)
    with pytest.raises(VaultError, match="大小上限"):
        EncryptedStore.restore_backup(tmp_path / "target.db", big, "Backup-Pass-123")
    assert not (tmp_path / "target.db").exists(), "被拒绝的超大文件不得改动或生成数据库"


def test_wrong_header_and_short_backup_rejected(tmp_path):
    fake = tmp_path / "fake.mbak"
    fake.write_bytes(b"NOTABACKUP" + b"0" * 200)
    with pytest.raises(OSError, match="文件头"):
        file_picker.check_backup_header(fake)
    short = tmp_path / "short.mbak"
    short.write_bytes(b"EXECFUNDMB1" + b"0" * 4)
    with pytest.raises(VaultError, match="格式不正确"):
        EncryptedStore.inspect_backup_file(short)


def test_restore_cleans_saf_temp_and_failure_keeps_data(session, tmp_path):
    c = session.controller
    c.save_case(c.new_case("（2026）执保全号", "保全"))
    backup = c.create_backup(tmp_path / "safe.mbak", "Backup-Pass-123")

    # 模拟 SAF 导入产生的唯一临时副本（错误口令 → 失败）
    temp_import = file_picker._temp_copy_name("safe.mbak")
    temp_import.write_bytes(backup.read_bytes())
    with pytest.raises(Exception):
        c.restore_backup(temp_import, "错误口令000")
    assert not temp_import.exists(), "恢复失败后 SAF 临时副本必须清理"
    assert any(x.case_no == "（2026）执保全号" for x in c.repo.list_cases()), "恢复失败不得破坏原数据"

    # 正确口令：恢复成功并清理临时副本，数据为新备份内容
    c.save_case(c.new_case("（2026）执新增号", "新增"))
    backup2 = c.create_backup(tmp_path / "safe2.mbak", "Backup-Pass-123")
    temp_ok = file_picker._temp_copy_name("safe2.mbak")
    temp_ok.write_bytes(backup2.read_bytes())
    c.restore_backup(temp_ok, "Backup-Pass-123")
    assert not temp_ok.exists()
    names = {x.case_no for x in c.repo.list_cases()}
    assert "（2026）执新增号" in names and "（2026）执保全号" in names
    leftovers = [p.name for p in tmp_path.iterdir() if "before-restore" in p.name or ".restore-" in p.name]
    assert leftovers == [], f"恢复成功后不应残留回滚副本：{leftovers}"
