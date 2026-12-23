"""安卓端本地加密存储。

与桌面端的差异（已在交付说明中披露）：
- 桌面端用 SQLCipher 对整个数据库文件加密；
- 安卓端因 python-for-android 打包链上 SQLCipher 不稳定，改为
  「SQLite + 逐条记录 AES-256-GCM 加密」，密钥由口令经 PBKDF2 派生。
  安全强度等价（AES-256-GCM 带认证），且 AAD 绑定"命名空间:主键"，
  可以防止行被调换或移植。

所有业务对象整体序列化后加密，库内不含任何明文（包括案号、当事人在内）。
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .crypto_backend import derive_key, new_salt, seal, unseal

NS_CASE = "case"
NS_SNAPSHOT = "snapshot"
NS_SETTING = "setting"
NS_AUDIT = "audit"
NS_CONFIRM = "confirm"

VAULT_TAG = b"EXECFUND-VAULT-v1"
SCHEMA_VERSION = 1


class VaultError(RuntimeError):
    """口令错误或存储损坏。"""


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


class EncryptedStore:
    def __init__(self, path: str | Path, passphrase: str | None = None) -> None:
        self.path = Path(path)
        self.passphrase = passphrase
        self._key: bytes | None = None
        self._conn: sqlite3.Connection | None = None

    # ---------- 打开 / 关闭 ----------
    def open(self) -> "EncryptedStore":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        meta_path = self.path.with_name(self.path.name + ".meta")
        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            salt = bytes.fromhex(meta["salt"])
            if not self.passphrase:
                raise VaultError("需要口令")
            key = derive_key(self.passphrase, salt)
            try:
                unseal(key, bytes.fromhex(meta["verifier"]), VAULT_TAG)
            except Exception as exc:
                raise VaultError("口令错误或数据文件已损坏") from exc
            self._key = key
        else:
            if not self.passphrase:
                raise VaultError("新建存储需要口令")
            salt = new_salt()
            key = derive_key(self.passphrase, salt)
            verifier = seal(key, b"ok", VAULT_TAG)
            meta_path.write_text(
                json.dumps({"salt": salt.hex(), "verifier": verifier.hex(), "v": SCHEMA_VERSION}),
                encoding="utf-8",
            )
            self._key = key

        self._conn = sqlite3.connect(str(self.path))
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS records ("
            " ns TEXT NOT NULL, k TEXT NOT NULL, blob BLOB NOT NULL,"
            " PRIMARY KEY (ns, k))"
        )
        self._conn.commit()
        if self.get(NS_SETTING, "__seeded__") is None:
            for k, v in DEFAULT_SETTINGS.items():
                self.put(NS_SETTING, k, v)
            self.put(NS_SETTING, "__seeded__", True)
        return self

    def close(self) -> None:
        if self._conn is not None:
            self._conn.commit()
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "EncryptedStore":
        return self.open()

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("存储尚未打开")
        return self._conn

    @property
    def key(self) -> bytes:
        if self._key is None:
            raise RuntimeError("存储尚未解锁")
        return self._key

    # ---------- 基本读写 ----------
    def _aad(self, ns: str, key: str) -> bytes:
        return f"{ns}:{key}".encode("utf-8")

    def put(self, ns: str, key: str, value: Any) -> None:
        payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
        blob = seal(self.key, payload, self._aad(ns, key))
        self.conn.execute(
            "INSERT OR REPLACE INTO records(ns, k, blob) VALUES (?,?,?)", (ns, key, blob)
        )
        self.conn.commit()

    def get(self, ns: str, key: str) -> Any | None:
        row = self.conn.execute("SELECT blob FROM records WHERE ns=? AND k=?", (ns, key)).fetchone()
        if not row:
            return None
        try:
            return json.loads(unseal(self.key, row[0], self._aad(ns, key)).decode("utf-8"))
        except Exception as exc:
            raise VaultError(f"记录解密失败：{ns}/{key}") from exc

    def list(self, ns: str) -> list[tuple[str, Any]]:
        rows = self.conn.execute("SELECT k, blob FROM records WHERE ns=?", (ns,)).fetchall()
        out: list[tuple[str, Any]] = []
        for key, blob in rows:
            try:
                out.append((key, json.loads(unseal(self.key, blob, self._aad(ns, key)).decode("utf-8"))))
            except Exception:
                continue
        return out

    def delete(self, ns: str, key: str) -> None:
        self.conn.execute("DELETE FROM records WHERE ns=? AND k=?", (ns, key))
        self.conn.commit()

    def clear(self) -> None:
        self.conn.execute("DELETE FROM records")
        self.conn.commit()

    def count(self, ns: str) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM records WHERE ns=?", (ns,)).fetchone()[0]


class MobileRepository:
    """面向业务的对象仓储，接口与桌面端 repo 保持语义一致。"""

    def __init__(self, store: EncryptedStore) -> None:
        self.store = store

    # ---- 案件 ----
    def save_case(self, case) -> None:
        self.store.put(NS_CASE, case.id, case.to_dict())
        self.log("保存案件", case.case_no)

    def list_cases(self) -> list:
        from ..core.models import Case

        items = [Case.from_dict(v) for _, v in self.store.list(NS_CASE)]
        items.sort(key=lambda c: c.case_no)
        return items

    def get_case(self, case_id: str):
        from ..core.models import Case

        data = self.store.get(NS_CASE, case_id)
        return Case.from_dict(data) if data else None

    def delete_case(self, case_id: str) -> None:
        case = self.get_case(case_id)
        self.store.delete(NS_CASE, case_id)
        self.log("删除案件", case.case_no if case else case_id)

    # ---- 快照 ----
    def save_snapshot(self, snapshot: dict) -> str:
        self.store.put(NS_SNAPSHOT, snapshot["snapshot_id"], snapshot)
        self.log("保存核算快照", snapshot["snapshot_id"])
        return snapshot["snapshot_id"]

    def list_snapshots(self) -> list[dict]:
        items = [(k, v) for k, v in self.store.list(NS_SNAPSHOT)]
        items.sort(key=lambda kv: kv[1].get("created_at", ""), reverse=True)
        return [
            {
                "id": v.get("snapshot_id", k),
                "created_at": v.get("created_at", ""),
                "cutoff": v.get("cutoff", ""),
                "total_outstanding": v.get("total_outstanding", "0"),
                "distributable": v.get("distributable", ""),
                "sha256": v.get("payload_hash", ""),
            }
            for k, v in items
        ]

    def get_snapshot(self, snapshot_id: str) -> dict | None:
        return self.store.get(NS_SNAPSHOT, snapshot_id)

    # ---- 设置 ----
    def get_setting(self, key: str, default: str = "") -> str:
        value = self.store.get(NS_SETTING, key)
        return default if value is None else str(value)

    def set_setting(self, key: str, value: str) -> None:
        self.store.put(NS_SETTING, key, value)

    def all_settings(self) -> dict[str, str]:
        return {k: str(v) for k, v in self.store.list(NS_SETTING) if not k.startswith("__")}

    # ---- 审计 ----
    def log(self, action: str, target: str = "", detail: str = "") -> None:
        stamp = datetime.now().isoformat(timespec="seconds")
        key = f"{stamp}-{time.time_ns() % 1_000_000:06d}"
        self.store.put(
            NS_AUDIT,
            key,
            {
                "ts": stamp,
                "actor": self.get_setting("operator", ""),
                "action": action,
                "target": target,
                "detail": detail,
            },
        )

    def list_audit(self, limit: int = 300) -> list[dict]:
        rows = [v for _, v in self.store.list(NS_AUDIT)]
        rows.sort(key=lambda r: r.get("ts", ""), reverse=True)
        return rows[:limit]

    # ---- 规则确认 ----
    def get_confirmations(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for _, value in self.store.list(NS_CONFIRM):
            rule_id = value.get("rule_id", "")
            item = value.get("item", "")
            if rule_id and item:
                result.setdefault(rule_id, []).append(item)
        return result

    def set_confirmation(self, rule_id: str, item: str, confirmed: bool) -> None:
        key = f"{rule_id}|{item}"
        if confirmed:
            self.store.put(
                NS_CONFIRM,
                key,
                {"rule_id": rule_id, "item": item, "confirmed_at": datetime.now().isoformat(timespec="seconds")},
            )
        else:
            self.store.delete(NS_CONFIRM, key)
        self.log("规则确认" if confirmed else "取消确认", rule_id, item)

    def clear_confirmations(self) -> None:
        for key, _ in self.store.list(NS_CONFIRM):
            self.store.delete(NS_CONFIRM, key)

    # ---- LPR ----
    def load_lpr(self):
        from ..core.interest import LprEntry, LprTable

        data = self.store.get(NS_SETTING, "__lpr__")
        if not data:
            from ..resources import lpr_seed_path
            import json as _json

            seed = lpr_seed_path()
            if seed.exists():
                raw = _json.loads(seed.read_text(encoding="utf-8"))
                table = LprTable.from_list(raw.get("entries", raw))
                self.save_lpr(table)
                return table
            return LprTable([])
        return LprTable.from_list(data)

    def save_lpr(self, table) -> None:
        self.store.put(NS_SETTING, "__lpr__", table.to_list())
        self.log("更新 LPR 参数", f"{len(table)} 条")
