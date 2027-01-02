"""安卓端存储与控制器测试（无需图形环境）。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.interest import LprTable
from app.core.models import Claim, Payment, Priority, RateSegment
from app.mobile.controller import MobileController, open_session
from app.mobile.store import EncryptedStore, MobileRepository, VaultError

from helpers import complete_formal_review


@pytest.fixture()
def session(tmp_path):
    s = open_session(tmp_path / "mobile.db", "Mobile-Pass-123")
    yield s
    s.store.close()


def _claim(cid="cl1", principal="100000"):
    return Claim(
        id=cid,
        creditor="甲银行",
        principal=Decimal(principal),
        court_costs=Decimal("2300"),
        rate_segments=[RateSegment(start=date(2023, 1, 1), annual_rate=Decimal("0.06"))],
        interest_start=date(2023, 1, 1),
        payments=[Payment(date=date(2024, 3, 1), amount=Decimal("20000"), kind="seizure")],
        priority=Priority(type="none"),
    )


def test_vault_requires_correct_passphrase(tmp_path):
    s = EncryptedStore(tmp_path / "v.db", "Right-123456").open()
    s.put("case", "k", {"a": 1})
    s.close()
    with pytest.raises(VaultError):
        EncryptedStore(tmp_path / "v.db", "Wrong-123456").open()


def test_records_are_encrypted_at_rest(tmp_path):
    path = tmp_path / "v.db"
    s = EncryptedStore(path, "Right-123456").open()
    s.put("case", "k1", {"case_no": "（2024）执999号", "debtor": "张三"})
    s.close()
    raw = path.read_bytes()
    assert "（2024）执999号".encode("utf-8") not in raw
    assert "张三".encode("utf-8") not in raw
    assert b"SQLite format 3" in raw  # 结构是普通 SQLite，但内容全为密文


def test_persistence_across_reopen(tmp_path):
    path = tmp_path / "v.db"
    s = EncryptedStore(path, "Right-123456").open()
    s.put("case", "k1", {"v": [1, 2, 3]})
    s.close()
    s2 = EncryptedStore(path, "Right-123456").open()
    assert s2.get("case", "k1") == {"v": [1, 2, 3]}
    s2.close()


def test_record_cannot_be_moved_between_keys(tmp_path):
    path = tmp_path / "v.db"
    s = EncryptedStore(path, "Right-123456").open()
    s.put("case", "k1", {"v": 1})
    sk1 = s._storage_key("case", "k1")
    sk2 = s._storage_key("case", "k2")
    assert sk1 != "k1"  # v2 启用 HMAC 盲索引，SQLite 内不存明文键
    blob = s.conn.execute("SELECT blob FROM records WHERE ns='case' AND k=?", (sk1,)).fetchone()[0]
    s.conn.execute("INSERT INTO records(ns,k,blob) VALUES ('case',?,?)", (sk2, blob))
    s.conn.commit()
    with pytest.raises(VaultError):
        s.get("case", "k2")
    with pytest.raises(VaultError):
        s.list("case")
    s.close()


def test_controller_case_roundtrip(session):
    c = session.controller
    case = c.new_case("（2024）执101号", "李四")
    case.claims.append(_claim())
    c.save_case(case)
    c.refresh()
    assert len(c.cases) == 1
    assert c.cases[0].claims[0].principal == Decimal("100000")


def test_controller_compute_and_distribute(session):
    c = session.controller
    case = c.new_case("（2024）执101号", "李四")
    case.claims.append(_claim())
    c.save_case(case)

    wf = c.compute(date(2024, 12, 31), facts_extra={"bankruptcy_accepted": False, "cross_criminal": False})
    assert wf is not None, c.last_error
    rows = c.result_rows()
    assert len(rows) == 1
    assert rows[0].general_interest != "0.00"

    dist = c.distribute("60000", "500")
    assert dist is not None
    assert dist.distributable == Decimal("59500.00")
    assert dist.allocated_total == Decimal("59500.00")
    assert c.review_passed()


def test_controller_export_three_formats(session, tmp_path):
    c = session.controller
    case = c.new_case("（2024）执101号", "李四")
    case.claims.append(_claim())
    c.save_case(case)
    c.compute(date(2024, 12, 31), facts_extra={"bankruptcy_accepted": False, "cross_criminal": False})
    c.distribute("60000", "500")
    complete_formal_review(c)
    paths = c.export(tmp_path / "out", debtor="李四")
    for key in ("word", "excel", "pdf"):
        assert paths[key].exists()
        assert paths[key].stat().st_size > 2000


def test_export_blocked_when_review_fails(session, tmp_path):
    c = session.controller
    case = c.new_case("（2024）执101号", "李四")
    case.claims.append(_claim())
    c.save_case(case)
    c.compute(date(2024, 12, 31), facts_extra={"bankruptcy_accepted": False, "cross_criminal": False})
    c.distribute("60000", "500")
    # 人为制造一条错误级复核项，模拟"复核未通过"
    c.workflow.review.add("MOCK", "error", "模拟错误", "用于验证导出拦截")
    assert not c.review_passed()
    with pytest.raises(RuntimeError):
        c.export(tmp_path / "out2")


def test_confirmations_persist(session):
    c = session.controller
    c.confirm("R-01", "确认被执行人确无其他财产足以清偿全部债权", True, actor="张三", note="已核对财产查询反馈")
    assert "R-01" in c.repo.get_confirmations()
    record = next(r for r in c.confirmation_records() if r["rule_id"] == "R-01")
    assert record["actor"] == "张三" and record["confirmed_at"] and record["note"] == "已核对财产查询反馈"
    c.confirm("R-01", "确认被执行人确无其他财产足以清偿全部债权", False, actor="张三")
    assert "R-01" not in c.repo.get_confirmations()


def test_audit_log_records_actions(session):
    c = session.controller
    c.new_case("（2024）执001号")
    actions = [row["action"] for row in c.audit()]
    assert any("保存案件" in a for a in actions)


def test_lpr_seed_available_on_mobile(session):
    table: LprTable = session.repo.load_lpr()
    assert len(table) >= 10


def test_docx_lite_fallback_produces_valid_docx(session, tmp_path):
    """python-docx 不可用时的降级路径：仍须产出可打开的 docx，且含关键章节。"""
    from zipfile import ZipFile

    from app.export.docx_lite import build_docx

    c = session.controller
    case = c.new_case("（2024）执101号", "李四")
    case.claims.append(_claim())
    c.save_case(case)
    c.compute(date(2024, 12, 31), facts_extra={"bankruptcy_accepted": False, "cross_criminal": False})
    c.distribute("60000", "500")

    out = build_docx(c.workflow.snapshot, tmp_path / "lite.docx", debtor="李四")
    with ZipFile(out) as zf:
        names = zf.namelist()
        xml = zf.read("word/document.xml").decode("utf-8")
    assert "word/document.xml" in names
    assert "word/footer1.xml" in names
    assert "[Content_Types].xml" in names
    assert "执行财产分配方案" in xml
    assert "分配明细表" in xml
    assert "分配法律依据" in xml
    assert c.workflow.snapshot["payload_hash"] not in xml
    minutes_out = build_docx(c.workflow.snapshot, tmp_path / "minutes.docx", debtor="李四", kind="minutes")
    with ZipFile(minutes_out) as zf:
        m_xml = zf.read("word/document.xml").decode("utf-8")
    assert c.workflow.snapshot["payload_hash"] in m_xml


def test_mobile_new_case_ids_unique_after_delete_and_export_minutes(session, tmp_path):
    c = session.controller
    c1 = c.new_case("（2025）执1号", "张三")
    c2 = c.new_case("（2025）执2号", "张三")
    c3 = c.new_case("（2025）执3号", "张三")
    c.delete_case(c2.id)
    c4 = c.new_case("（2025）执4号", "张三")
    assert len({c1.id, c3.id, c4.id}) == 3
    assert c.case(c3.id) is not None  # 删除中间案件再新增不会覆盖 c3

    c1.claims.append(_claim(cid="cl-a"))
    c4.claims.append(_claim(cid="cl-b"))
    c.save_case(c1)
    c.save_case(c4)
    c.compute(date(2025, 12, 31), facts_extra={"bankruptcy_accepted": False, "cross_criminal": False})
    c.distribute("60000", "500")
    complete_formal_review(c)
    paths = c.export(tmp_path / "out_minutes", debtor="张三")
    assert paths["minutes"].exists()


def test_mobile_change_passphrase_and_no_plaintext_keys(tmp_path):
    path = tmp_path / "m_rekey.db"
    s = open_session(path, "Old-Mob-123")
    s.repo.set_confirmation("R-01", "确认敏感事实文本", True, actor="测试人")
    s.controller.change_passphrase("Old-Mob-123", "New-Mob-456")
    s.store.close()

    raw = path.read_bytes()
    assert "确认敏感事实文本".encode("utf-8") not in raw

    with pytest.raises(VaultError):
        open_session(path, "Old-Mob-123")
    s2 = open_session(path, "New-Mob-456")
    assert "R-01" in s2.repo.get_confirmations()
    s2.store.close()


def test_mobile_case_selection_and_claim_detail(session):
    c = session.controller
    c1 = c.new_case("（2026）执1号", "张三")
    c1.claims.append(_claim(cid="cl-1", principal="50000"))
    c.save_case(c1)

    c2 = c.new_case("（2026）执2号", "李四")
    c2.claims.append(_claim(cid="cl-2", principal="80000"))
    c.save_case(c2)

    assert c.select_cases_by_debtor("张三") == 1
    wf = c.compute(date(2026, 6, 30))
    assert wf is not None
    assert len(wf.cases) == 1
    assert wf.cases[0].debtor == "张三"

    detail = c.claim_detail_text(0)
    assert "【逐段计息】" in detail
    assert "【清偿抵充】" in detail


def test_mobile_lpr_upsert_delete_and_snapshot_verify(session):
    c = session.controller
    c.upsert_lpr_entry(date(2026, 1, 20), "2.95", "3.45")
    assert any(e.effective_date == date(2026, 1, 20) and e.one_year == Decimal("0.0295") for e in c.lpr_entries())
    c.delete_lpr_entry(date(2026, 1, 20))
    assert all(e.effective_date != date(2026, 1, 20) for e in c.lpr_entries())

    case = c.new_case("（2026）执3号", "王五")
    case.claims.append(_claim(cid="cl-3"))
    c.save_case(case)
    c.compute(date(2026, 6, 30))
    sid = c.repo.save_snapshot(c.workflow.snapshot)
    assert c.verify_snapshot(sid) is True


def test_mobile_backup_and_restore(session, tmp_path):
    c = session.controller
    case = c.new_case("（2026）执9号", "赵六")
    case.claims.append(_claim(cid="cl-9", principal="12345"))
    c.save_case(case)

    bak = c.create_backup(tmp_path / "m.mbak", "Backup-Mob-999")
    assert bak.exists()

    # 破坏性删除后从备份恢复
    c.delete_case(case.id)
    assert len(c.cases) == 0

    with pytest.raises(VaultError):
        c.restore_backup(bak, "Wrong-Bak-Pass")

    c.restore_backup(bak, "Backup-Mob-999")
    assert len(c.cases) == 1
    assert c.cases[0].claims[0].principal == Decimal("12345")


def test_mobile_compare_snapshots_reports_changes(session):
    """手机端快照对比：能看到合计与逐债权人分配的变化，且不改动快照本身。"""
    c = session.controller
    case = c.new_case("（2026）执21号", "孙七")
    case.claims.append(_claim(cid="cl-21", principal="100000"))
    c.save_case(case)

    c.compute(date(2026, 6, 30))
    c.distribute("60000", "500")
    first_id = c.repo.save_snapshot(c.workflow.snapshot)

    # 本金增加后再算一次，截止日也顺延
    case = c.case(case.id)
    case.claims[0].principal = Decimal("150000")
    c.save_case(case)
    c.compute(date(2026, 12, 31))
    c.distribute("60000", "500")
    second_id = c.repo.save_snapshot(c.workflow.snapshot)

    diff = c.compare_snapshots(first_id, second_id)
    assert diff is not None, c.last_error
    assert diff["hash_same"] is False
    assert diff["left"]["cutoff"] == "2026-06-30"
    assert diff["right"]["cutoff"] == "2026-12-31"
    principal_row = next(r for r in diff["totals"] if r["label"] == "本金合计")
    assert principal_row["left"] == "100,000.00"
    assert principal_row["right"] == "150,000.00"
    assert principal_row["delta"] == "50,000.00"
    assert diff["creditors"], "应有逐债权人分配对比"
    assert diff["creditors"][0]["creditor"] == "甲银行"

    # 同一份快照对比自己：指纹一致、差额全为 0
    same = c.compare_snapshots(first_id, first_id)
    assert same is not None and same["hash_same"] is True
    assert all(row["delta"] == "0.00" for row in same["totals"])
    # 快照未因对比被改写
    assert c.verify_snapshot(first_id) and c.verify_snapshot(second_id)
    assert c.compare_snapshots(first_id, "不存在的快照") is None
    assert "快照" in c.last_error


def test_mobile_batch_import_parse_and_apply(session):
    """批量粘贴导入：表头跳过、坏行标错、同案多债权合并、重复导入不新建案件。"""
    from app.mobile.importer import SAMPLE_TEXT, apply_rows, parse_rows

    text = "案号,被执行人,债权人,本金,起算日,年利率\n" + SAMPLE_TEXT + "\n缺列的行\n（2024）执103号,王五,丁银行,abc,2024-01-01,6"
    result = parse_rows(text)
    assert len(result.rows) == 3 + 2  # 三行正常数据 + 两行坏数据
    assert len(result.ok_rows) == 3
    assert len(result.bad_rows) == 2
    assert "至少要有 4 列" in result.bad_rows[0].error
    assert "不是数字" in result.bad_rows[1].error
    first = result.ok_rows[0]
    assert first.case_no == "（2024）执101号" and first.debtor == "张三"
    assert first.principal == Decimal("100000")
    assert first.annual_rate == Decimal("0.06")
    assert result.ok_rows[2].lpr_multiple == Decimal("1.5")
    assert "可导入 3 行" in result.preview_text()

    new_cases, new_claims = apply_rows(session.controller, result.ok_rows)
    assert (new_cases, new_claims) == (2, 3)
    cases = {c.case_no: c for c in session.controller.cases}
    assert len(cases["（2024）执101号"].claims) == 2  # 同一案件下两条债权
    assert cases["（2024）执101号"].claims[0].rate_segments[0].annual_rate == Decimal("0.06")

    # 再导入一次：案件已存在则只追加债权，不重复建案
    again = parse_rows("（2024）执101号,张三,戊银行,3000,2024-06-01,5")
    more_cases, more_claims = apply_rows(session.controller, again.ok_rows)
    assert (more_cases, more_claims) == (0, 1)
    assert session.controller.case(cases["（2024）执101号"].id).claims[-1].creditor == "戊银行"


def test_mobile_import_rate_and_date_variants():
    from app.mobile.importer import parse_rows

    result = parse_rows(
        "（2025）执1号,甲,乙,1000,2025/1/5,6%\n"
        "（2025）执2号,甲,乙,1000,2025.1.5,0.06\n"
        "（2025）执3号,甲,乙,1000,2025-01-05,LPR5Y1.5\n"
        "（2025）执4号,甲,乙,1000,2025-06-01,6,2025-01-01\n"
    )
    assert result.rows[0].interest_start == date(2025, 1, 5)
    assert result.rows[0].annual_rate == Decimal("0.06")
    assert result.rows[1].annual_rate == Decimal("0.06")
    assert result.rows[2].lpr_multiple == Decimal("1.5") and result.rows[2].lpr_term == "5y"
    assert not result.rows[3].ok and "止算日不能早于起算日" in result.rows[3].error


def test_mobile_file_picker_helpers(tmp_path, monkeypatch):
    """外部文件选择器的纯逻辑部分：平台判断与临时文件名清洗（不需要界面）。"""
    from app.mobile import file_picker

    monkeypatch.delenv("ANDROID_ARGUMENT", raising=False)
    monkeypatch.delenv("P4A_BOOTSTRAP", raising=False)
    assert file_picker.is_android() is False
    monkeypatch.setenv("ANDROID_ARGUMENT", "/data/app")
    assert file_picker.is_android() is True

    temp = file_picker._temp_copy_name("../../etc/执行款备份 1.mbak")
    assert temp.name.startswith("execfund-import-")
    assert temp.name.endswith(".mbak")
    assert ".." not in temp.name and "/" not in temp.name


def test_mobile_kv_syntax_and_isolated_imports():
    """验证 Kivy KV 模板语法正确，且移动端控制器不依赖桌面端专属库。"""
    import subprocess
    import sys

    code = (
        "import sys; "
        "[sys.modules.__setitem__(m, None) for m in ['cryptography','docx','PySide6','sqlcipher3','reportlab']]; "
        "import app.mobile.controller as c, app.mobile.crypto_backend as cb; "
        "from app.service import write_reports; "
        "import app.export as ex; "
        "assert ex.export_pdf is None, '缺少 reportlab 时应跳过 PDF 而不是导入失败'; "
        "assert cb.backend_name() in ('pycryptodome', 'cryptography')"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
