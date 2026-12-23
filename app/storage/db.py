"""SQLite + 透明加密数据库访问层（支持 SQLCipher 与跨平台 AES-256-GCM 整库加密）。

加密策略：
- 优先使用 SQLCipher（sqlcipher3）；若当前平台无 SQLCipher 驱动（如 Windows 无编译环境），
  自动启用「内存 SQLite + 整库 AES-256-GCM 原子落盘」，磁盘文件绝不出现 "SQLite format 3" 明文头；
- 仅当两类加密后端均不可用且显式传入 allow_plaintext=True 时才允许明文运行，
  并在 meta 表与界面持续标注"未加密"警告。
"""

from __future__ import annotations

import hmac
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..version import SCHEMA_VERSION
from .crypto import (
    SALT_SIZE,
    EncryptionError,
    EncryptionUnavailable,
    atomic_write_bytes,
    decrypt_db_bytes,
    derive_key,
    encrypt_db_bytes,
    is_aes_db_file,
    key_hex,
    load_or_create_salt,
    write_salt,
)

try:  # pragma: no cover - 取决于运行环境
    from sqlcipher3 import dbapi2 as _sqlcipher

    HAVE_SQLCIPHER = True
except Exception:  # pragma: no cover
    _sqlcipher = None
    HAVE_SQLCIPHER = False

HAVE_AES_DB = hasattr(sqlite3.Connection, "serialize") and hasattr(sqlite3.Connection, "deserialize")
HAVE_ENCRYPTION = HAVE_SQLCIPHER or HAVE_AES_DB


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cases (
    id           TEXT PRIMARY KEY,
    case_no      TEXT NOT NULL,
    debtor       TEXT,
    debtor_type  TEXT,
    judgment_no  TEXT,
    measure_date TEXT,
    updated_at   TEXT NOT NULL,
    payload      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshots (
    id               TEXT PRIMARY KEY,
    created_at       TEXT NOT NULL,
    cutoff           TEXT,
    engine_version   TEXT,
    rules_version    TEXT,
    total_outstanding TEXT,
    distributable    TEXT,
    sha256           TEXT NOT NULL,
    payload          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    ts     TEXT NOT NULL,
    actor  TEXT,
    action TEXT NOT NULL,
    target TEXT,
    detail TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS lpr_rates (
    effective_date TEXT PRIMARY KEY,
    one_year       TEXT NOT NULL,
    five_year      TEXT
);

CREATE TABLE IF NOT EXISTS rule_confirmations (
    scope        TEXT NOT NULL DEFAULT '__global__',
    rule_id      TEXT NOT NULL,
    item         TEXT NOT NULL,
    confirmed_at TEXT NOT NULL,
    PRIMARY KEY (scope, rule_id, item)
);

CREATE INDEX IF NOT EXISTS idx_snapshots_created ON snapshots(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts DESC);
"""

DEFAULT_SETTINGS = {
    "lpr_verified": "0",
    "day_basis": "365",
    "double_start_rule": "next_day",
    "double_base_includes_costs": "0",
    "double_base_includes_fixed_interest": "0",
    "allocation_order": "cost,general_interest,principal,double_interest",
    "tie_break": "largest_remainder",
    "operator": "",
}


class Database:
    """封装连接、建表、版本迁移、审计写入与加密落盘。"""

    def __init__(
        self,
        path: str | Path,
        passphrase: str | None = None,
        allow_plaintext: bool = False,
    ) -> None:
        self.path = Path(path)
        self.passphrase = passphrase
        self.allow_plaintext = allow_plaintext
        self.encrypted = False
        self.encryption_backend = "plaintext"
        self._conn: Any = None
        self._key: bytes | None = None

    # ---------- 连接 ----------
    @property
    def conn(self) -> Any:
        if self._conn is None:
            raise RuntimeError("数据库尚未打开")
        return self._conn

    def open(self) -> "Database":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        exists = self.path.exists() and self.path.stat().st_size > 0
        is_plain_sqlite = False
        if exists:
            with open(self.path, "rb") as fh:
                is_plain_sqlite = fh.read(16) == b"SQLite format 3\x00"

        if exists and is_aes_db_file(self.path):
            self._open_aes_encrypted()
        elif exists and is_plain_sqlite:
            if not self.allow_plaintext:
                raise EncryptionUnavailable(
                    "检测到目标文件为明文 SQLite 数据库，已拒绝以明文方式打开；"
                    "若确需演示，请使用 --plaintext 参数。"
                )
            self._open_plaintext()
        elif HAVE_SQLCIPHER and not (self.allow_plaintext and not self.passphrase):
            self._open_sqlcipher()
        elif HAVE_AES_DB and not (self.allow_plaintext and not self.passphrase):
            self._open_aes_encrypted()
        else:
            if not self.allow_plaintext:
                raise EncryptionUnavailable(
                    "当前环境缺少可用数据库加密能力，已拒绝以明文方式打开数据库。"
                )
            self._open_plaintext()
        self._configure()
        self._ensure_schema()
        return self

    def _open_sqlcipher(self) -> None:
        if not self.passphrase:
            raise EncryptionUnavailable("打开加密数据库需要口令")
        salt = load_or_create_salt(self.path)
        self._key = derive_key(self.passphrase, salt)
        conn = _sqlcipher.connect(str(self.path))
        conn.execute(f"PRAGMA key = \"x'{key_hex(self._key)}'\"")
        conn.execute("PRAGMA cipher_page_size = 4096")
        try:
            conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except Exception as exc:
            conn.close()
            raise EncryptionUnavailable("口令错误或数据库文件已损坏") from exc
        self._conn = conn
        self.encrypted = True
        self.encryption_backend = "sqlcipher"

    def _open_aes_encrypted(self) -> None:
        if not self.passphrase:
            raise EncryptionUnavailable("打开加密数据库需要口令")
        if not HAVE_AES_DB:
            raise EncryptionUnavailable("当前 Python sqlite3 不支持内存序列化加密")
        salt = load_or_create_salt(self.path)
        key = derive_key(self.passphrase, salt)
        conn = sqlite3.connect(":memory:")
        if self.path.exists() and self.path.stat().st_size > 0:
            raw = self.path.read_bytes()
            try:
                plain = decrypt_db_bytes(raw, key)
            except EncryptionError as exc:
                conn.close()
                raise EncryptionUnavailable(str(exc)) from exc
            try:
                conn.deserialize(plain)
                conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
            except Exception as exc:
                conn.close()
                raise EncryptionUnavailable("口令错误或数据库文件已损坏") from exc
        self._key = key
        self._conn = conn
        self.encrypted = True
        self.encryption_backend = "aes-256-gcm"

    def _open_plaintext(self) -> None:
        self._conn = sqlite3.connect(str(self.path))
        self.encrypted = False
        self.encryption_backend = "plaintext"

    def _configure(self) -> None:
        self.conn.execute("PRAGMA foreign_keys = ON")
        if self.encryption_backend != "aes-256-gcm":
            try:
                self.conn.execute("PRAGMA journal_mode = WAL")
            except Exception:
                pass

    def flush(self) -> None:
        """将当前状态安全落盘（AES-256-GCM 模式下整库认证加密并原子替换磁盘文件）。"""
        if self._conn is None:
            return
        self._conn.commit()
        if self.encryption_backend == "aes-256-gcm":
            if self._key is None:
                raise EncryptionError("数据库密钥未初始化")
            plain = self._conn.serialize()
            blob = encrypt_db_bytes(plain, self._key)
            atomic_write_bytes(self.path, blob, chmod_600=True)
        elif self.encryption_backend == "sqlcipher":
            try:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass

    def _ensure_schema(self) -> None:
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()
        row = self.conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if row is None:
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?)", ("schema_version", str(SCHEMA_VERSION))
            )
        else:
            existing = int(row[0])
            if existing > SCHEMA_VERSION:
                raise RuntimeError(
                    f"数据库版本（{existing}）高于程序支持的版本（{SCHEMA_VERSION}），请升级程序"
                )
            if existing < 2:
                self._migrate_v1_to_v2()
        self.conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('encryption', ?)",
            (self.encryption_backend,),
        )
        for key, value in DEFAULT_SETTINGS.items():
            self.conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, value))
        self.conn.commit()
        self._seed_lpr()
        self.flush()

    def _migrate_v1_to_v2(self) -> None:
        """Schema v1 → v2：为 rule_confirmations 增加 scope 列，支持按案件批次隔离人工确认。"""
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(rule_confirmations)").fetchall()]
        if "scope" not in cols:
            self.conn.executescript(
                """
                ALTER TABLE rule_confirmations RENAME TO _rule_confirmations_v1;
                CREATE TABLE rule_confirmations (
                    scope        TEXT NOT NULL DEFAULT '__global__',
                    rule_id      TEXT NOT NULL,
                    item         TEXT NOT NULL,
                    confirmed_at TEXT NOT NULL,
                    PRIMARY KEY (scope, rule_id, item)
                );
                INSERT INTO rule_confirmations(scope, rule_id, item, confirmed_at)
                SELECT '__global__', rule_id, item, confirmed_at FROM _rule_confirmations_v1;
                DROP TABLE _rule_confirmations_v1;
                """
            )
        self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', '2')")
        self.conn.commit()

    def _seed_lpr(self) -> None:
        count = self.conn.execute("SELECT COUNT(*) FROM lpr_rates").fetchone()[0]
        if count:
            return
        seed_path = Path(__file__).resolve().parent.parent / "rules" / "lpr_seed.json"
        from ..resources import lpr_seed_path

        seeded = lpr_seed_path()
        if seeded.exists():
            seed_path = seeded
        if not seed_path.exists():
            return
        data = json.loads(seed_path.read_text(encoding="utf-8"))
        for item in data.get("entries", []):
            self.conn.execute(
                "INSERT OR IGNORE INTO lpr_rates(effective_date, one_year, five_year) VALUES (?,?,?)",
                (item["effective_date"], item["one_year"], item.get("five_year")),
            )
        self.conn.commit()

    def change_passphrase(self, old_passphrase: str, new_passphrase: str) -> None:
        """修改加密数据库口令，并生成新盐重新派生密钥。"""
        if not self.encrypted or self._key is None:
            raise EncryptionError("当前数据库未加密，无法修改口令")
        if len(new_passphrase or "") < 6:
            raise EncryptionError("新口令至少 6 位")
        current_salt = load_or_create_salt(self.path)
        old_key = derive_key(old_passphrase, current_salt)
        if not hmac.compare_digest(old_key, self._key):
            raise EncryptionError("原口令不正确")

        new_salt = os.urandom(SALT_SIZE)
        new_key = derive_key(new_passphrase, new_salt)
        if self.encryption_backend == "sqlcipher":
            self.conn.execute(f"PRAGMA rekey = \"x'{key_hex(new_key)}'\"")
            self.conn.commit()
            write_salt(self.path, new_salt)
            self._key = new_key
            self.passphrase = new_passphrase
        elif self.encryption_backend == "aes-256-gcm":
            self.conn.commit()
            plain = self.conn.serialize()
            blob = encrypt_db_bytes(plain, new_key)
            atomic_write_bytes(self.path, blob, chmod_600=True)
            write_salt(self.path, new_salt)
            self._key = new_key
            self.passphrase = new_passphrase
        else:
            raise EncryptionError("不支持修改口令的后端类型")
        self.log("修改数据库口令", self.path.name)

    def close(self) -> None:
        if self._conn is not None:
            self.flush()
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "Database":
        return self.open()

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---------- 通用操作 ----------
    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        cur = self.conn.execute(sql, params)
        self.flush()
        return cur

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> None:
        self.conn.executemany(sql, rows)
        self.flush()

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple]:
        return list(self.conn.execute(sql, params).fetchall())

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> tuple | None:
        return self.conn.execute(sql, params).fetchone()

    # ---------- 设置 ----------
    def get_setting(self, key: str, default: str = "") -> str:
        row = self.query_one("SELECT value FROM settings WHERE key=?", (key,))
        return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (key, value))

    def all_settings(self) -> dict[str, str]:
        return {k: v for k, v in self.query("SELECT key, value FROM settings")}

    # ---------- 审计 ----------
    def log(self, action: str, target: str = "", detail: str = "") -> None:
        actor = self.get_setting("operator", "")
        self.execute(
            "INSERT INTO audit_log(ts, actor, action, target, detail) VALUES (?,?,?,?,?)",
            (datetime.now().isoformat(timespec="seconds"), actor, action, target, detail),
        )

    def list_audit(self, limit: int = 500) -> list[tuple]:
        return self.query(
            "SELECT ts, actor, action, target, detail FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
        )
