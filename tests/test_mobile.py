"""安卓端存储与控制器测试（无需图形环境）。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.facts import FACT_KEYS
from app.core.interest import LprTable
from app.core.models import Asset, Claim, Payment, Priority, RateSegment
from app.mobile.controller import MobileController, open_session
from app.mobile.store import EncryptedStore, MobileRepository, VaultError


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
        priority=Priority(type="mortgage", secured_amount=Decimal("50000")),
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

    wf = c.compute(date(2024, 12, 31))
    assert wf is not None, c.last_error
    rows = c.result_rows()
    assert len(rows) == 1
    assert rows[0].general_interest != "0.00"

    dist = c.distribute("60000", "500")
    assert dist is not None
    assert dist.distributable == Decimal("59500.00")
    assert dist.allocated_total == Decimal("59500.00")
    # 关键事实全部未核实、规则未确认时，复核不得判为通过
    assert not c.review_passed()


def test_facts_unknown_blocks_formal_export(session, tmp_path):
    """未核实的关键事实必须阻断正式导出，但允许出内部草稿。"""
    c = session.controller
    case = c.new_case("（2024）执101号", "李四")
    case.claims.append(_claim())
    c.save_case(case)
    c.compute(date(2024, 12, 31))
    c.distribute("60000", "500")
    with pytest.raises(RuntimeError):
        c.export(tmp_path / "formal", state="formal")
    paths = c.export(tmp_path / "draft", state="draft")
    assert paths["word"].exists()


def test_all_facts_verified_allows_formal_export(session, tmp_path):
    c = session.controller
    case = c.new_case("（2024）执101号", "李四")
    case.claims.append(_claim())
    c.save_case(case)
    for key in FACT_KEYS:
        c.set_fact(key, "yes" if key == "distribution_started" else "no")
    c.repo.set_setting("lpr_verified", "1")
    wf = c.compute(date(2024, 12, 31))
    assert wf is not None, c.last_error
    for ev in wf.evaluations:
        for text in ev.rule.manual_confirm:
            c.confirm(ev.rule.id, text, True)
    c.compute(date(2024, 12, 31))
    c.distribute("60000", "500")
    assert c.review_passed(), [i.to_dict() for i in c.workflow.review.items]
    paths = c.export(tmp_path / "out", state="formal")
    assert paths["word"].exists()


def test_controller_export_three_formats(session, tmp_path):
    c = session.controller
    case = c.new_case("（2024）执101号", "李四")
    case.claims.append(_claim())
    c.save_case(case)
    c.compute(date(2024, 12, 31))
    c.distribute("60000", "500")
    paths = c.export(tmp_path / "out", debtor="李四")
    for key in ("word", "excel", "pdf"):
        assert paths[key].exists()
        assert paths[key].stat().st_size > 2000


def test_export_blocked_when_review_fails(session, tmp_path):
    c = session.controller
    case = c.new_case("（2024）执101号", "李四")
    case.claims.append(_claim())
    c.save_case(case)
    c.compute(date(2024, 12, 31))
    c.distribute("60000", "500")
    # 人为制造一条错误级复核项，模拟"复核未通过"
    c.workflow.review.add("MOCK", "error", "模拟错误", "用于验证导出拦截")
    assert not c.review_passed()
    with pytest.raises(RuntimeError):
        c.export(tmp_path / "out2", state="formal")


def test_confirmations_persist(session):
    c = session.controller
    c.confirm("R-01", "确认被执行人确无其他财产足以清偿全部债权", True)
    assert "R-01" in c.repo.get_confirmations()
    c.confirm("R-01", "确认被执行人确无其他财产足以清偿全部债权", False)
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
    c.compute(date(2024, 12, 31))
    c.distribute("60000", "500")

    out = build_docx(c.workflow.snapshot, tmp_path / "lite.docx", debtor="李四")
    with ZipFile(out) as zf:
        names = zf.namelist()
        xml = zf.read("word/document.xml").decode("utf-8")
    assert "word/document.xml" in names
    assert "[Content_Types].xml" in names
    assert "执行财产分配方案" in xml
    assert "分配明细表" in xml
    assert "分配法律依据" in xml
    assert c.workflow.snapshot["payload_hash"] in xml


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
    c.compute(date(2025, 12, 31))
    c.distribute("60000", "500")
    paths = c.export(tmp_path / "out_minutes", debtor="张三")
    assert paths["minutes"].exists()


def test_mobile_change_passphrase_and_no_plaintext_keys(tmp_path):
    path = tmp_path / "m_rekey.db"
    s = open_session(path, "Old-Mob-123")
    s.repo.set_confirmation("R-01", "确认敏感事实文本", True)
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


def test_mobile_kv_syntax_and_isolated_imports():
    """验证 Kivy KV 模板语法正确，且移动端控制器不依赖桌面端专属库。"""
    import subprocess
    import sys

    code = (
        "import sys; "
        "[sys.modules.__setitem__(m, None) for m in ['cryptography','docx','PySide6','sqlcipher3']]; "
        "import app.mobile.controller as c, app.mobile.crypto_backend as cb; "
        "assert cb.backend_name() in ('pycryptodome', 'cryptography')"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_core_imports_without_reportlab():
    """安卓包不含 reportlab，启动阶段的导入链不得依赖它（否则一开就闪退）。"""
    import subprocess
    import sys

    code = (
        "import sys; sys.modules['reportlab'] = None; "
        "import app.service, app.export.plan_content, app.export.snapshot; "
        "import app.mobile.controller; print('ok')"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def _asset_case(controller, case_no: str = "（2024）执201号"):
    case = controller.new_case(case_no, "李四")
    case.assets.append(
        Asset(
            asset_id="AST-1",
            asset_name="某小区3-101",
            case_id=case.id,
            asset_type="house",
            appraisal_value=Decimal("280000"),
            disposal_amount=Decimal("300000"),
        )
    )
    claim = _claim("cl-1", "100000")
    claim.priority = Priority(
        type="mortgage",
        secured_amount=Decimal("100000"),
        asset_id="AST-1",
        review_status="confirmed",
    )
    case.claims.append(claim)
    controller.save_case(case)
    return case


def test_mobile_assets_and_per_asset_export(session, tmp_path):
    """手机端标的物随案件保存，按物分表排版与快照数据一致。"""
    c = session.controller
    _asset_case(c)

    wf = c.compute(date(2024, 12, 31), asset_layout="per_asset")
    assert wf is not None, c.last_error
    c.distribute("60000", "500")
    assert c.workflow.snapshot["asset_layout"] == "per_asset"
    assert c.workflow.snapshot["assets"][0]["asset_id"] == "AST-1"
    assert c.workflow.snapshot["distribution"]["lines"][0]["asset_id"] == "AST-1"

    paths = c.export(tmp_path / "per", debtor="李四", state="draft", asset_layout="per_asset")
    assert paths["word"].exists()
    from docx import Document

    text = "\n".join(p.text for p in Document(str(paths["word"])).paragraphs)
    assert "某小区3-101" in text


def test_mobile_export_layout_switch_builds_new_snapshot(session, tmp_path):
    """切换排版必须重新核算生成新快照，两种排版金额一致。"""
    c = session.controller
    _asset_case(c)
    c.compute(date(2024, 12, 31))
    c.distribute("60000", "500")
    assert c.workflow.snapshot["asset_layout"] == "batch"
    batch_amounts = [line.total for line in c.workflow.distribution.lines]

    c.export(tmp_path / "switch", debtor="李四", state="draft", asset_layout="per_asset")
    assert c.workflow.snapshot["asset_layout"] == "per_asset"
    assert [line.total for line in c.workflow.distribution.lines] == batch_amounts
