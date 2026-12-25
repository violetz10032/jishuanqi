"""安卓端本地加密存储。

与桌面端的差异（已在交付说明中披露）：
- 桌面端优先用 SQLCipher（或跨平台整库 AES-256-GCM）对整个数据库文件加密；
- 安卓端因 python-for-android 打包链上 SQLCipher 不稳定，改为
  「SQLite + 逐条记录 AES-256-GCM 加密 + 主键 HMAC-SHA256 盲索引」，
  密钥由口令经 PBKDF2-HMAC-SHA256 派生，AAD 绑定「命名空间:存储主键」，
  既可防止行被调换或移植，也避免规则确认原文与审计时间戳等元数据以明文落盘。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import tempfile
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
NS_TASK = "task"
NS_DRAFT = "draft"
NS_ASSET = "asset"

VAULT_TAG = b"EXECFUND-VAULT-v1"
MOBILE_BACKUP_MAGIC = b"EXECFUNDMB1"
MOBILE_BACKUP_AAD = b"EXECFUND-MOBILE-BACKUP-v1"
SCHEMA_VERSION = 2
DEFAULT_CONFIRM_SCOPE = "__global__"

# 备份文件大小上限（防止超大/恶意文件一次性读入内存；正常单机数据库远小于该值）
MAX_BACKUP_BYTES = 64 * 1024 * 1024
STREAM_CHUNK = 256 * 1024


def _atomic_write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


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
        self._format_version: int = SCHEMA_VERSION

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
            self._format_version = int(meta.get("v", 1))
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
            self._format_version = SCHEMA_VERSION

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

    # ---------- 盲索引与加解密 ----------
    def _storage_key(self, ns: str, key: str, *, key_bytes: bytes | None = None, version: int | None = None) -> str:
        ver = self._format_version if version is None else version
        if ver < 2:
            return key
        k = self.key if key_bytes is None else key_bytes
        return hmac.new(k, f"{ns}:{key}".encode("utf-8"), hashlib.sha256).hexdigest()

    def _aad(self, ns: str, storage_key: str) -> bytes:
        return f"{ns}:{storage_key}".encode("utf-8")

    def _encode_envelope(self, key: str, value: Any, *, version: int | None = None) -> bytes:
        ver = self._format_version if version is None else version
        if ver < 2:
            return json.dumps(value, ensure_ascii=False).encode("utf-8")
        return json.dumps({"k": key, "v": value}, ensure_ascii=False).encode("utf-8")

    def _decode_envelope(self, ns: str, storage_key: str, raw: bytes) -> tuple[str, Any]:
        decoded = json.loads(raw.decode("utf-8"))
        if self._format_version < 2:
            return storage_key, decoded
        if not isinstance(decoded, dict) or "k" not in decoded or "v" not in decoded:
            raise VaultError(f"存储记录格式损坏：{ns}")
        return str(decoded["k"]), decoded["v"]

    def put(self, ns: str, key: str, value: Any) -> None:
        sk = self._storage_key(ns, key)
        payload = self._encode_envelope(key, value)
        blob = seal(self.key, payload, self._aad(ns, sk))
        self.conn.execute(
            "INSERT OR REPLACE INTO records(ns, k, blob) VALUES (?,?,?)", (ns, sk, blob)
        )
        self.conn.commit()

    def get(self, ns: str, key: str) -> Any | None:
        sk = self._storage_key(ns, key)
        row = self.conn.execute("SELECT blob FROM records WHERE ns=? AND k=?", (ns, sk)).fetchone()
        if not row:
            return None
        try:
            raw = unseal(self.key, row[0], self._aad(ns, sk))
            _, val = self._decode_envelope(ns, sk, raw)
            return val
        except VaultError:
            raise
        except Exception as exc:
            raise VaultError(f"记录解密失败：{ns}") from exc

    def list(self, ns: str) -> list[tuple[str, Any]]:
        rows = self.conn.execute("SELECT k, blob FROM records WHERE ns=?", (ns,)).fetchall()
        out: list[tuple[str, Any]] = []
        for sk, blob in rows:
            try:
                raw = unseal(self.key, blob, self._aad(ns, sk))
                biz_key, val = self._decode_envelope(ns, sk, raw)
                out.append((biz_key, val))
            except Exception as exc:
                raise VaultError(f"记录完整性校验失败，数据可能已被篡改：{ns}") from exc
        return out

    def delete(self, ns: str, key: str) -> None:
        sk = self._storage_key(ns, key)
        self.conn.execute("DELETE FROM records WHERE ns=? AND k=?", (ns, sk))
        self.conn.commit()

    def clear(self) -> None:
        self.conn.execute("DELETE FROM records")
        self.conn.commit()

    def count(self, ns: str) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM records WHERE ns=?", (ns,)).fetchone()[0]

    def change_passphrase(self, old_passphrase: str, new_passphrase: str) -> None:
        """修改移动端存储口令，并使用新盐全量重加密（同时升级到 v2 盲索引格式）。"""
        if len(new_passphrase or "") < 6:
            raise VaultError("新口令至少 6 位")
        meta_path = self.path.with_name(self.path.name + ".meta")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        old_salt = bytes.fromhex(meta["salt"])
        old_key = derive_key(old_passphrase, old_salt)
        if not hmac.compare_digest(old_key, self.key):
            raise VaultError("原口令不正确")

        # 先全量解密校验，确保数据完整无损
        rows = self.conn.execute("SELECT ns, k, blob FROM records").fetchall()
        decrypted: list[tuple[str, str, Any]] = []
        for ns, sk, blob in rows:
            try:
                raw = unseal(self.key, blob, self._aad(ns, sk))
                biz_key, val = self._decode_envelope(ns, sk, raw)
                decrypted.append((ns, biz_key, val))
            except Exception as exc:
                raise VaultError("存在损坏记录，无法完成口令重加密") from exc

        salt_new = new_salt()
        key_new = derive_key(new_passphrase, salt_new)
        verifier_new = seal(key_new, b"ok", VAULT_TAG)

        reencrypted: list[tuple[str, str, bytes]] = []
        for ns, biz_key, val in decrypted:
            sk_new = self._storage_key(ns, biz_key, key_bytes=key_new, version=SCHEMA_VERSION)
            payload = self._encode_envelope(biz_key, val, version=SCHEMA_VERSION)
            reencrypted.append((ns, sk_new, seal(key_new, payload, self._aad(ns, sk_new))))

        with self.conn:
            self.conn.execute("DELETE FROM records")
            self.conn.executemany("INSERT INTO records(ns, k, blob) VALUES (?,?,?)", reencrypted)

        meta_path.write_text(
            json.dumps({"salt": salt_new.hex(), "verifier": verifier_new.hex(), "v": SCHEMA_VERSION}),
            encoding="utf-8",
        )
        self._key = key_new
        self.passphrase = new_passphrase
        self._format_version = SCHEMA_VERSION

    def create_backup(self, dest: str | Path, backup_passphrase: str) -> Path:
        """导出安卓端加密备份（打包 mobile.db 与 mobile.db.meta，经 PBKDF2 + AES-256-GCM 封装）。"""
        if len(backup_passphrase or "") < 6:
            raise VaultError("备份口令至少 6 位")
        self.conn.commit()
        meta_path = self.path.with_name(self.path.name + ".meta")
        if not meta_path.exists() or not self.path.exists():
            raise VaultError("存储文件不存在，无法创建备份")
        db_size = self.path.stat().st_size
        if db_size > MAX_BACKUP_BYTES:
            raise VaultError(f"数据库文件 {db_size} 字节超过备份大小上限（{MAX_BACKUP_BYTES // 1048576} MB），已取消备份")
        payload = json.dumps(
            {
                "v": self._format_version,
                "meta": meta_path.read_text(encoding="utf-8"),
                "db_b64": base64.b64encode(self.path.read_bytes()).decode("ascii"),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        salt = new_salt()
        key = derive_key(backup_passphrase, salt)
        blob = MOBILE_BACKUP_MAGIC + salt + seal(key, payload, MOBILE_BACKUP_AAD)
        return _atomic_write(Path(dest), blob)

    @staticmethod
    def inspect_backup_file(src: str | Path) -> int:
        """备份文件预检（不整体读入）：存在、大小上限、文件头魔数。返回文件字节数。"""
        path = Path(src)
        if not path.is_file():
            raise VaultError("备份文件不存在")
        size = path.stat().st_size
        if size > MAX_BACKUP_BYTES:
            raise VaultError(
                f"备份文件 {size} 字节超过大小上限（{MAX_BACKUP_BYTES // 1048576} MB），已拒绝导入"
            )
        min_len = len(MOBILE_BACKUP_MAGIC) + 16 + 12 + 16
        if size < min_len:
            raise VaultError("备份文件格式不正确或已损坏")
        with path.open("rb") as fh:
            head = fh.read(len(MOBILE_BACKUP_MAGIC))
        if head != MOBILE_BACKUP_MAGIC:
            raise VaultError("备份文件格式不正确或已损坏（文件头不匹配）")
        return size

    @staticmethod
    def _read_backup_limited(path: Path) -> bytes:
        """分块读取备份文件并在累计超限时立即中止（避免超大文件占满内存）。"""
        buf = bytearray()
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(STREAM_CHUNK)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > MAX_BACKUP_BYTES:
                    raise VaultError(
                        f"备份文件超过大小上限（{MAX_BACKUP_BYTES // 1048576} MB），已中止读取"
                    )
        return bytes(buf)

    @classmethod
    def restore_backup(cls, db_path: str | Path, src: str | Path, backup_passphrase: str) -> Path:
        """原子恢复安卓端加密备份；调用前应先关闭当前 EncryptedStore 连接。

        流程：预检文件大小/文件头 → 限流读取 → 解密并完整校验（口令、完整性、
        JSON 结构、SQLite 文件头、meta 可解析）→ 写临时文件 → 备份原文件 → 原子替换。
        任一步失败都不改动原数据库；成功后清理回滚副本。
        """
        source = Path(src)
        cls.inspect_backup_file(source)
        blob = cls._read_backup_limited(source)
        if not blob.startswith(MOBILE_BACKUP_MAGIC):
            raise VaultError("备份文件格式不正确或已损坏")
        body = blob[len(MOBILE_BACKUP_MAGIC) :]
        salt, encrypted = body[:16], body[16:]
        key = derive_key(backup_passphrase, salt)
        try:
            raw = unseal(key, encrypted, MOBILE_BACKUP_AAD)
        except Exception as exc:
            raise VaultError("备份解密失败：口令错误或文件已被篡改") from exc
        try:
            bundle = json.loads(raw.decode("utf-8"))
            if not isinstance(bundle, dict):
                raise ValueError("结构不正确")
            db_bytes = base64.b64decode(bundle["db_b64"])
            meta_text = str(bundle["meta"])
            meta_obj = json.loads(meta_text)
            if not isinstance(meta_obj, dict) or "salt" not in meta_obj or "verifier" not in meta_obj:
                raise ValueError("meta 缺少必要字段")
        except Exception as exc:
            raise VaultError("备份内容已损坏或结构与预期不符") from exc
        if not db_bytes.startswith(b"SQLite format 3\x00"):
            raise VaultError("备份内的数据库文件头不正确，已拒绝恢复")

        target = Path(db_path)
        meta_target = target.with_name(target.name + ".meta")
        target.parent.mkdir(parents=True, exist_ok=True)
        db_tmp = target.with_name(f".{target.name}.restore-{os.getpid()}.tmp")
        meta_tmp = meta_target.with_name(f".{meta_target.name}.restore-{os.getpid()}.tmp")
        db_old = target.with_suffix(target.suffix + ".before-restore")
        meta_old = meta_target.with_suffix(meta_target.suffix + ".before-restore")
        replaced_db = False
        try:
            _atomic_write(db_tmp, db_bytes)
            _atomic_write(meta_tmp, meta_text.encode("utf-8"))
            if target.exists():
                shutil.copy2(target, db_old)
            if meta_target.exists():
                shutil.copy2(meta_target, meta_old)
            os.replace(db_tmp, target)
            replaced_db = True
            os.replace(meta_tmp, meta_target)
        except Exception as exc:
            # 回滚：任一替换失败都恢复原数据库
            if replaced_db and db_old.exists():
                try:
                    os.replace(db_old, target)
                except OSError:
                    pass
            for leftover in (db_tmp, meta_tmp):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass
            raise VaultError(f"恢复写入失败，已回滚原数据：{exc}") from exc
        for old in (db_old, meta_old):
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass
        return target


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

    # ---- 执行标的物 ----
    def save_asset(self, asset) -> None:
        self.store.put(NS_ASSET, asset.asset_id, asset.to_dict())
        self.log("保存执行标的物", f"{asset.asset_name}（{asset.asset_id}）")

    def list_assets(self) -> list:
        from ..core.models import EnforcementAsset

        items = [EnforcementAsset.from_dict(v) for _, v in self.store.list(NS_ASSET)]
        items.sort(key=lambda a: (a.disposal_date or a.asset_id))
        return items

    def get_asset(self, asset_id: str):
        from ..core.models import EnforcementAsset

        data = self.store.get(NS_ASSET, asset_id)
        return EnforcementAsset.from_dict(data) if data else None

    def delete_asset(self, asset_id: str) -> None:
        asset = self.get_asset(asset_id)
        self.store.delete(NS_ASSET, asset_id)
        self.log("删除执行标的物", asset.asset_name if asset else asset_id)

    # ---- 核算任务 ----
    def save_task(self, task, *, log: bool = False) -> None:
        """保存一条核算任务（含界面进度与输入草稿），用于断点续做。

        默认不写审计日志：界面自动保存很频繁，只有状态变化等关键动作才留痕。
        """
        task.touch()
        self.store.put(NS_TASK, task.id, task.to_dict())
        if log:
            self.log("保存核算任务", task.display_name, f"状态 {task.status}")

    def list_tasks(self) -> list:
        from .tasks import MobileTask

        items = [MobileTask.from_dict(v) for _, v in self.store.list(NS_TASK)]
        items.sort(key=lambda t: t.updated_at, reverse=True)
        return items

    def get_task(self, task_id: str):
        from .tasks import MobileTask

        data = self.store.get(NS_TASK, task_id)
        return MobileTask.from_dict(data) if data else None

    def delete_task(self, task_id: str) -> None:
        task = self.get_task(task_id)
        self.store.delete(NS_TASK, task_id)
        self.log("删除核算任务", task.display_name if task else task_id)

    # ---- 编辑草稿（防止误退出丢数据） ----
    def save_draft(self, key: str, data: dict) -> None:
        self.store.put(NS_DRAFT, key, dict(data))

    def get_draft(self, key: str) -> dict | None:
        value = self.store.get(NS_DRAFT, key)
        return value if isinstance(value, dict) else None

    def clear_draft(self, key: str) -> None:
        self.store.delete(NS_DRAFT, key)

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

    # ---- 规则确认（支持按案件批次作用域隔离） ----
    def get_confirmations(self, scope: str = DEFAULT_CONFIRM_SCOPE) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for _, value in self.store.list(NS_CONFIRM):
            rec_scope = value.get("scope", DEFAULT_CONFIRM_SCOPE)
            if rec_scope != scope:
                continue
            rule_id = value.get("rule_id", "")
            item = value.get("item", "")
            if rule_id and item:
                result.setdefault(rule_id, []).append(item)
        return result

    def set_confirmation(
        self,
        rule_id: str,
        item: str,
        confirmed: bool,
        scope: str = DEFAULT_CONFIRM_SCOPE,
        *,
        actor: str = "",
        note: str = "",
    ) -> None:
        """记录规则确认事项：确认人、时间、事项、说明完整留痕。"""
        key = f"{scope}|{rule_id}|{item}"
        if confirmed:
            who = (actor or "").strip() or self.get_setting("operator", "")
            if not who:
                raise ValueError("确认规则事项必须填写确认人")
            self.store.put(
                NS_CONFIRM,
                key,
                {
                    "scope": scope,
                    "rule_id": rule_id,
                    "item": item,
                    "confirmed_at": datetime.now().isoformat(timespec="seconds"),
                    "actor": who,
                    "note": (note or "").strip(),
                },
            )
            self.log("规则事项确认", f"{rule_id} ({scope})", f"{item}；确认人 {who}")
        else:
            self.store.delete(NS_CONFIRM, key)
            # 兼容清理早期不带 scope 前缀的旧记录
            if scope == DEFAULT_CONFIRM_SCOPE:
                self.store.delete(NS_CONFIRM, f"{rule_id}|{item}")
            self.log("取消规则确认", f"{rule_id} ({scope})", item)

    def list_confirmation_records(self, scope: str = DEFAULT_CONFIRM_SCOPE) -> list[dict]:
        """返回指定作用域内的规则确认留痕（rule_id / item / actor / confirmed_at / note）。"""
        rows = []
        for _, value in self.store.list(NS_CONFIRM):
            if value.get("scope", DEFAULT_CONFIRM_SCOPE) == scope:
                rows.append(dict(value))
        rows.sort(key=lambda r: (r.get("rule_id", ""), r.get("item", "")))
        return rows

    def clear_confirmations(self, scope: str | None = None) -> None:
        for key, value in self.store.list(NS_CONFIRM):
            if scope is None or value.get("scope", DEFAULT_CONFIRM_SCOPE) == scope:
                self.store.delete(NS_CONFIRM, key)

    # ---- LPR ----
    def load_lpr(self):
        from ..core.interest import LprTable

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
