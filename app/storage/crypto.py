"""加密与密钥派生。

- 数据库：优先 SQLCipher；当运行环境无 SQLCipher 原生驱动（如 Windows 无编译环境）时，
  自动使用「内存 SQLite + 整库 AES-256-GCM 原子落盘」，磁盘文件同样不出现 SQLite 明文头。
- 备份文件：AES-256-GCM 整包加密，任何一位被篡改都会导致解密失败。
- 盐值保存在与数据库同目录的 `.salt` 文件中；盐本身不是秘密，
  但没有口令无法由盐推出密钥。
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BACKUP_MAGIC = b"EXECFUND\x01"
BACKUP_AAD = b"EXECFUND-BACKUP-v1"
DB_AES_MAGIC = b"EXECFUNDDB\x02"
DB_AES_AAD = b"EXECFUND-AESDB-v1"
SALT_SIZE = 16
NONCE_SIZE = 12
TAG_SIZE = 16
KEY_SIZE = 32

# scrypt 参数：N=2^15, r=8, p=1 约需 32MB 内存，普通办案电脑可承受
_SCRYPT_N = 2 ** 15
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_MAXMEM = 128 * 1024 * 1024


class EncryptionError(RuntimeError):
    """加密/解密失败。"""


class EncryptionUnavailable(EncryptionError):
    """当前环境缺少数据库加密能力。"""


def derive_key(passphrase: str, salt: bytes) -> bytes:
    if not passphrase:
        raise EncryptionError("口令不能为空")
    return hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=KEY_SIZE,
        maxmem=_SCRYPT_MAXMEM,
    )


def key_hex(key: bytes) -> str:
    return key.hex()


def atomic_write_bytes(path: str | Path, data: bytes, *, chmod_600: bool = False) -> Path:
    """使用同目录临时文件 + os.replace 原子写盘，避免断电或中断造成半截文件损坏。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if chmod_600:
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def load_or_create_salt(db_path: str | Path) -> bytes:
    path = Path(db_path)
    salt_path = path.with_name(path.name + ".salt")
    if salt_path.exists():
        data = salt_path.read_bytes()
        if len(data) != SALT_SIZE:
            raise EncryptionError("盐文件损坏")
        return data
    salt = os.urandom(SALT_SIZE)
    atomic_write_bytes(salt_path, salt, chmod_600=True)
    return salt


def write_salt(db_path: str | Path, salt: bytes) -> Path:
    if len(salt) != SALT_SIZE:
        raise EncryptionError("盐长度非法")
    path = Path(db_path)
    salt_path = path.with_name(path.name + ".salt")
    return atomic_write_bytes(salt_path, salt, chmod_600=True)


def encrypt_db_bytes(data: bytes, key: bytes) -> bytes:
    nonce = os.urandom(NONCE_SIZE)
    ciphertext = AESGCM(key).encrypt(nonce, data, DB_AES_AAD)
    return DB_AES_MAGIC + nonce + ciphertext


def decrypt_db_bytes(blob: bytes, key: bytes) -> bytes:
    if not blob.startswith(DB_AES_MAGIC):
        raise EncryptionError("数据库加密容器格式不正确")
    min_len = len(DB_AES_MAGIC) + NONCE_SIZE + TAG_SIZE
    if len(blob) < min_len:
        raise EncryptionError("数据库文件已截断或损坏")
    body = blob[len(DB_AES_MAGIC):]
    nonce, ciphertext = body[:NONCE_SIZE], body[NONCE_SIZE:]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, DB_AES_AAD)
    except InvalidTag as exc:
        raise EncryptionError("口令错误或数据库文件已损坏") from exc


def is_aes_db_file(path: str | Path) -> bool:
    p = Path(path)
    if not p.exists() or p.stat().st_size < len(DB_AES_MAGIC):
        return False
    with open(p, "rb") as fh:
        return fh.read(len(DB_AES_MAGIC)) == DB_AES_MAGIC


def encrypt_bytes(data: bytes, key: bytes) -> bytes:
    nonce = os.urandom(NONCE_SIZE)
    ciphertext = AESGCM(key).encrypt(nonce, data, BACKUP_AAD)
    return BACKUP_MAGIC + nonce + ciphertext


def decrypt_bytes(blob: bytes, key: bytes) -> bytes:
    if not blob.startswith(BACKUP_MAGIC):
        raise EncryptionError("备份文件格式不正确")
    min_len = len(BACKUP_MAGIC) + NONCE_SIZE + TAG_SIZE
    if len(blob) < min_len:
        raise EncryptionError("备份文件已截断或损坏")
    body = blob[len(BACKUP_MAGIC):]
    nonce, ciphertext = body[:NONCE_SIZE], body[NONCE_SIZE:]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, BACKUP_AAD)
    except InvalidTag as exc:
        raise EncryptionError("备份文件解密失败：口令错误或文件已被篡改") from exc


def encrypt_file(src: str | Path, dst: str | Path, key: bytes) -> Path:
    data = Path(src).read_bytes()
    return atomic_write_bytes(dst, encrypt_bytes(data, key))


def decrypt_file(src: str | Path, dst: str | Path, key: bytes) -> Path:
    data = decrypt_bytes(Path(src).read_bytes(), key)
    return atomic_write_bytes(dst, data)


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------- 带口令的整包加密封装（用于备份文件） ----------
BUNDLE_MAGIC = b"EXECFUNDB1"


def seal_bytes(data: bytes, passphrase: str) -> bytes:
    """用口令加密封装任意数据：MAGIC | salt(16) | nonce(12) | ciphertext。"""
    salt = os.urandom(SALT_SIZE)
    key = derive_key(passphrase, salt)
    nonce = os.urandom(NONCE_SIZE)
    ciphertext = AESGCM(key).encrypt(nonce, data, BACKUP_AAD)
    return BUNDLE_MAGIC + salt + nonce + ciphertext


def open_bytes(blob: bytes, passphrase: str) -> bytes:
    if not blob.startswith(BUNDLE_MAGIC):
        raise EncryptionError("备份文件格式不正确或不是本程序生成的备份")
    min_len = len(BUNDLE_MAGIC) + SALT_SIZE + NONCE_SIZE + TAG_SIZE
    if len(blob) < min_len:
        raise EncryptionError("备份文件已截断或损坏")
    body = blob[len(BUNDLE_MAGIC):]
    salt, body = body[:SALT_SIZE], body[SALT_SIZE:]
    nonce, ciphertext = body[:NONCE_SIZE], body[NONCE_SIZE:]
    key = derive_key(passphrase, salt)
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, BACKUP_AAD)
    except InvalidTag as exc:
        raise EncryptionError("备份解密失败：口令错误或文件已被篡改") from exc
