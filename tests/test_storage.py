"""存储层测试：加密、快照、审计、备份恢复。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.storage import repo
from app.storage.crypto import EncryptionError
from app.storage.db import HAVE_ENCRYPTION, Database

from helpers import case, claim

pytestmark = pytest.mark.skipif(not HAVE_ENCRYPTION, reason="需要数据库加密后端")


def open_db(tmp_path, password="Test-Pass-123"):
    db = Database(tmp_path / "data.db", password)
    return db.open()


def test_database_is_encrypted_on_disk(tmp_path):
    db = open_db(tmp_path)
    db.close()
    head = (tmp_path / "data.db").read_bytes()[:16]
    assert head != b"SQLite format 3\x00"
    assert (tmp_path / "data.db.salt").exists()


def test_wrong_password_rejected(tmp_path):
    db = open_db(tmp_path)
    db.close()
    with pytest.raises(EncryptionError):
        Database(tmp_path / "data.db", "wrong-password").open()


def test_case_roundtrip_and_audit(tmp_path):
    db = open_db(tmp_path)
    c = case(claims=[claim(cid="cl1", principal="1000")])
    repo.save_case(db, c)
    loaded = repo.list_cases(db)
    assert len(loaded) == 1
    assert loaded[0].case_no == c.case_no
    assert loaded[0].claims[0].principal == Decimal("1000")
    logs = db.list_audit()
    assert any("保存案件" in row[2] for row in logs)
    db.close()


def test_snapshot_saved_and_verified(tmp_path):
    from app.core.interest import LprTable
    from app.rules.engine import RuleSet
    from app.service import run_workflow
    from datetime import date

    db = open_db(tmp_path)
    cases = [case(claims=[claim(cid="cl1", principal="1000", segments=[])])]
    wf = run_workflow(
        cases=cases,
        cutoff=date(2024, 12, 31),
        lpr=LprTable([]),
        rule_set=RuleSet.load(),
    )
    sid = repo.save_snapshot(db, wf.snapshot)
    loaded = repo.get_snapshot(db, sid)
    assert loaded is not None
    assert repo.verify_snapshot(loaded) is True
    loaded["cutoff"] = "1999-01-01"
    assert repo.verify_snapshot(loaded) is False
    db.close()


def test_backup_and_restore(tmp_path):
    db = open_db(tmp_path)
    repo.save_case(db, case(cid="c1", claims=[claim(cid="cl1", principal="500")]))
    backup_path = repo.create_backup(db, tmp_path / "b1.bak", "backup-pass")
    assert backup_path.exists()
    blob = backup_path.read_bytes()
    assert b"SQLite format 3" not in blob[:64]
    db.close()

    repo.restore_backup(tmp_path / "data.db", backup_path, "backup-pass")
    db2 = open_db(tmp_path)
    assert len(repo.list_cases(db2)) == 1
    db2.close()


def test_backup_wrong_password(tmp_path):
    db = open_db(tmp_path)
    backup_path = repo.create_backup(db, tmp_path / "b2.bak", "pass-a")
    db.close()
    with pytest.raises(EncryptionError):
        repo.restore_backup(tmp_path / "data.db", backup_path, "pass-b")


def test_lpr_seed_loaded(tmp_path):
    db = open_db(tmp_path)
    table = repo.load_lpr(db)
    assert len(table) >= 10
    db.close()


def test_change_passphrase_reencrypts_database(tmp_path):
    db = open_db(tmp_path, "Old-Pass-123")
    repo.save_case(db, case(cid="c1", claims=[claim(cid="cl1", principal="8888")]))
    db.change_passphrase("Old-Pass-123", "New-Pass-456")
    db.close()

    with pytest.raises(EncryptionError):
        Database(tmp_path / "data.db", "Old-Pass-123").open()

    db2 = Database(tmp_path / "data.db", "New-Pass-456").open()
    loaded = repo.list_cases(db2)
    assert len(loaded) == 1
    assert loaded[0].claims[0].principal == Decimal("8888")
    db2.close()


def test_confirmation_scopes_isolated(tmp_path):
    db = open_db(tmp_path)
    scope_a = repo.confirmation_scope_for_cases([case(cid="c1")])
    scope_b = repo.confirmation_scope_for_cases([case(cid="c2")])
    assert scope_a != scope_b
    repo.set_confirmation(db, "R-01", "确认事项1", True, scope=scope_a)
    assert "R-01" in repo.get_confirmations(db, scope=scope_a)
    assert "R-01" not in repo.get_confirmations(db, scope=scope_b)
    db.close()


def test_truncated_backup_raises_encryption_error(tmp_path):
    from app.storage.crypto import BUNDLE_MAGIC, open_bytes

    with pytest.raises(EncryptionError):
        open_bytes(BUNDLE_MAGIC + b"short", "any-pass")
