"""数据仓储：案件、快照、LPR、规则确认、备份恢复。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.interest import LprEntry, LprTable
from ..core.models import Case
from ..core.money import D
from .crypto import EncryptionError, atomic_write_bytes, open_bytes, seal_bytes, sha256_file
from .db import Database

BUNDLE_MAGIC = b"EXECFUNDDB1"
DEFAULT_CONFIRM_SCOPE = "__global__"


def confirmation_scope_for_cases(cases: list[Case]) -> str:
    """根据本次参与核算/分配的案件集生成稳定的规则确认作用域，避免跨案继承旧确认。"""
    ids = sorted({c.id for c in cases if getattr(c, "id", None)})
    if not ids:
        return DEFAULT_CONFIRM_SCOPE
    digest = hashlib.sha256("|".join(ids).encode("utf-8")).hexdigest()[:16]
    return f"batch:{digest}"


# ---------- 案件 ----------
def save_case(db: Database, case: Case) -> None:
    payload = json.dumps(case.to_dict(), ensure_ascii=False)
    db.execute(
        """
        INSERT INTO cases(id, case_no, debtor, debtor_type, judgment_no, measure_date, updated_at, payload)
        VALUES (?,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET
            case_no=excluded.case_no, debtor=excluded.debtor, debtor_type=excluded.debtor_type,
            judgment_no=excluded.judgment_no, measure_date=excluded.measure_date,
            updated_at=excluded.updated_at, payload=excluded.payload
        """,
        (
            case.id,
            case.case_no,
            case.debtor,
            case.debtor_type,
            case.judgment_no,
            case.measure_date.isoformat() if case.measure_date else None,
            datetime.now().isoformat(timespec="seconds"),
            payload,
        ),
    )
    db.log("保存案件", case.case_no)


def list_cases(db: Database) -> list[Case]:
    rows = db.query("SELECT payload FROM cases ORDER BY updated_at DESC")
    return [Case.from_dict(json.loads(r[0])) for r in rows]


def get_case(db: Database, case_id: str) -> Case | None:
    row = db.query_one("SELECT payload FROM cases WHERE id=?", (case_id,))
    return Case.from_dict(json.loads(row[0])) if row else None


def delete_case(db: Database, case_id: str) -> None:
    case = get_case(db, case_id)
    db.execute("DELETE FROM cases WHERE id=?", (case_id,))
    db.log("删除案件", case.case_no if case else case_id)


# ---------- 快照 ----------
def save_snapshot(db: Database, snapshot: dict[str, Any]) -> str:
    db.execute(
        """
        INSERT OR REPLACE INTO snapshots
        (id, created_at, cutoff, engine_version, rules_version, total_outstanding, distributable, sha256, payload)
        VALUES (?,?,?,?,?,?,?,?,?)
        """,
        (
            snapshot["snapshot_id"],
            snapshot["created_at"],
            snapshot.get("cutoff", ""),
            snapshot.get("engine_version", ""),
            snapshot.get("rules_version", ""),
            snapshot.get("total_outstanding", "0"),
            snapshot.get("distributable", ""),
            snapshot["payload_hash"],
            json.dumps(snapshot, ensure_ascii=False),
        ),
    )
    db.log("保存核算快照", snapshot["snapshot_id"], f"截止日 {snapshot.get('cutoff', '')}")
    return snapshot["snapshot_id"]


def list_snapshots(db: Database, limit: int = 100) -> list[dict[str, Any]]:
    rows = db.query(
        """
        SELECT id, created_at, cutoff, engine_version, rules_version, total_outstanding, distributable, sha256
        FROM snapshots ORDER BY created_at DESC LIMIT ?
        """,
        (limit,),
    )
    keys = [
        "id",
        "created_at",
        "cutoff",
        "engine_version",
        "rules_version",
        "total_outstanding",
        "distributable",
        "sha256",
    ]
    return [dict(zip(keys, r)) for r in rows]


def get_snapshot(db: Database, snapshot_id: str) -> dict[str, Any] | None:
    row = db.query_one("SELECT payload FROM snapshots WHERE id=?", (snapshot_id,))
    return json.loads(row[0]) if row else None


def verify_snapshot(snapshot: dict[str, Any]) -> bool:
    """校验快照内容未被篡改（重新计算 hash 比对）。"""
    from ..export.snapshot import compute_payload_hash

    body = {k: v for k, v in snapshot.items() if k != "payload_hash"}
    return compute_payload_hash(body) == snapshot.get("payload_hash")


# ---------- LPR ----------
def load_lpr(db: Database) -> LprTable:
    rows = db.query("SELECT effective_date, one_year, five_year FROM lpr_rates ORDER BY effective_date")
    entries = [
        LprEntry(
            effective_date=datetime.fromisoformat(r[0]).date(),
            one_year=D(r[1]),
            five_year=D(r[2]) if r[2] else None,
        )
        for r in rows
    ]
    return LprTable(entries)


def save_lpr(db: Database, table: LprTable) -> None:
    db.execute("DELETE FROM lpr_rates")
    db.executemany(
        "INSERT INTO lpr_rates(effective_date, one_year, five_year) VALUES (?,?,?)",
        [
            (e.effective_date.isoformat(), str(e.one_year), str(e.five_year) if e.five_year is not None else None)
            for e in table.entries
        ],
    )
    db.log("更新 LPR 参数", f"{len(table)} 条")


def import_lpr_json(db: Database, path: str | Path) -> LprTable:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    table = LprTable.from_list(data.get("entries", data))
    save_lpr(db, table)
    return table


# ---------- 规则确认 ----------
def get_confirmations(db: Database, scope: str = DEFAULT_CONFIRM_SCOPE) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for rule_id, item in db.query(
        "SELECT rule_id, item FROM rule_confirmations WHERE scope=?", (scope,)
    ):
        result.setdefault(rule_id, []).append(item)
    return result


def set_confirmation(
    db: Database,
    rule_id: str,
    item: str,
    confirmed: bool,
    scope: str = DEFAULT_CONFIRM_SCOPE,
) -> None:
    if confirmed:
        db.execute(
            "INSERT OR REPLACE INTO rule_confirmations(scope, rule_id, item, confirmed_at) VALUES (?,?,?,?)",
            (scope, rule_id, item, datetime.now().isoformat(timespec="seconds")),
        )
    else:
        db.execute(
            "DELETE FROM rule_confirmations WHERE scope=? AND rule_id=? AND item=?",
            (scope, rule_id, item),
        )
    db.log("规则确认" if confirmed else "取消确认", f"{rule_id} ({scope})", item)


def clear_confirmations(
    db: Database, rule_id: str | None = None, scope: str | None = None
) -> None:
    if scope is not None and rule_id is not None:
        db.execute("DELETE FROM rule_confirmations WHERE scope=? AND rule_id=?", (scope, rule_id))
    elif scope is not None:
        db.execute("DELETE FROM rule_confirmations WHERE scope=?", (scope,))
    elif rule_id is not None:
        db.execute("DELETE FROM rule_confirmations WHERE rule_id=?", (rule_id,))
    else:
        db.execute("DELETE FROM rule_confirmations")


# ---------- 备份 / 恢复 ----------
def create_backup(db: Database, dest: str | Path, passphrase: str) -> Path:
    """把数据库整包加密导出。备份文件即使被拷走，没有口令也无法读取。

    备份内容 = 魔数 + 数据库盐(16 字节) + 数据库文件。
    盐不是秘密，但必须与库一起保存，否则在另一台电脑恢复后无法用原口令派生密钥。
    """
    db.flush()
    salt_path = db.path.with_name(db.path.name + ".salt")
    salt = salt_path.read_bytes() if salt_path.exists() else b"\x00" * 16
    data = db.path.read_bytes()
    blob = seal_bytes(BUNDLE_MAGIC + salt[:16] + data, passphrase)
    dest_path = atomic_write_bytes(dest, blob)
    db.log("创建备份", dest_path.name, f"sha256={sha256_file(dest_path)[:16]}")
    return dest_path


def restore_backup(db_path: str | Path, src: str | Path, passphrase: str) -> Path:
    """从备份文件原子恢复数据库；调用前必须先关闭现有连接。"""
    blob = Path(src).read_bytes()
    data = open_bytes(blob, passphrase)
    if not data.startswith(BUNDLE_MAGIC):
        raise EncryptionError("备份内容格式不正确")
    body = data[len(BUNDLE_MAGIC):]
    if len(body) < 16 + 64:
        raise EncryptionError("备份中的数据库文件不完整")
    salt, db_bytes = body[:16], body[16:]

    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    salt_target = target.with_name(target.name + ".salt")

    if target.exists():
        shutil.copy2(target, target.with_suffix(target.suffix + ".before-restore"))
    if salt_target.exists():
        shutil.copy2(salt_target, salt_target.with_suffix(salt_target.suffix + ".before-restore"))

    atomic_write_bytes(target, db_bytes, chmod_600=True)
    if salt != b"\x00" * 16:
        atomic_write_bytes(salt_target, salt, chmod_600=True)
    for suffix in ("-wal", "-shm"):
        leftover = Path(str(target) + suffix)
        if leftover.exists():
            os.remove(leftover)
    return target
