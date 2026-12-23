"""SQLite + SQLCipher 数据库访问层。

加密策略：
- 优先使用 SQLCipher（sqlcipher3）；数据库文件不出现 "SQLite format 3" 明文头。
- 若运行环境缺少 SQLCipher 驱动，默认**拒绝启动**，以免在无提示的情况下写入明文库；
  只有显式传入 allow_plaintext=True 才会降级，并会在 meta 表中记录降级事实，
  界面与报告中持续显示"未加密"警告。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..version import SCHEMA_VERSION
from .crypto import (
    EncryptionUnavailable,
    derive_key,
    key_hex,
    load_or_create_salt,
)

try:  # pragma: no cover - 取决于运行环境
    from sqlcipher3 import dbapi2 as _sqlcipher

    HAVE_SQLCIPHER = True
except Exception:  # pragma: no cover
    _sqlcipher = None
    HAVE_SQLCIPHER = False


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
    rule_id      TEXT NOT NULL,
    item         TEXT NOT NULL,
    confirmed_at TEXT NOT NULL,
    PRIMARY KEY (rule_id, item)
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
    """封装连接、建表、审计写入。"""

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
        if HAVE_SQLCIPHER:
            self._open_encrypted()
        else:
            if not self.allow_plaintext:
                raise EncryptionUnavailable(
                    "当前环境缺少 SQLCipher 驱动，已拒绝以明文方式打开数据库。"
                    "请安装 sqlcipher3，或在明确知悉风险的情况下允许明文运行。"
                )
            self._open_plaintext()
        self._configure()
        self._ensure_schema()
        return self

    def _open_encrypted(self) -> None:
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

    def _open_plaintext(self) -> None:
        self._conn = sqlite3.connect(str(self.path))
        self.encrypted = False

    def _configure(self) -> None:
        self.conn.execute("PRAGMA foreign_keys = ON")
        try:
            self.conn.execute("PRAGMA journal_mode = WAL")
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
        self.conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('encryption', ?)",
            ("sqlcipher" if self.encrypted else "plaintext",),
        )
        for key, value in DEFAULT_SETTINGS.items():
            self.conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, value))
        self.conn.commit()
        self._seed_lpr()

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

    def close(self) -> None:
        if self._conn is not None:
            self._conn.commit()
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "Database":
        return self.open()

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---------- 通用操作 ----------
    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        cur = self.conn.execute(sql, params)
        self.conn.commit()
        return cur

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> None:
        self.conn.executemany(sql, rows)
        self.conn.commit()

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
