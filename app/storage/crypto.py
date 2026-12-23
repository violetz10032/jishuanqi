"""加密与密钥派生。

- 数据库：SQLCipher，密钥由用户口令经 scrypt 派生（32 字节），
  以原始十六进制密钥方式交给 SQLCipher，避免明文口令落盘。
- 备份文件：AES-256-GCM 整包加密，任何一位被篡改都会导致解密失败。
- 盐值保存在与数据库同目录的 `.salt` 文件中；盐本身不是秘密，
  但没有口令无法由盐推出密钥。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BACKUP_MAGIC = b"EXECFUND\x01"
BACKUP_AAD = b"EXECFUND-BACKUP-v1"
SALT_SIZE = 16
KEY_SIZE = 32

# scrypt 参数：N=2^15, r=8, p=1 约需 32MB 内存，普通办案电脑可承受
_SCRYPT_N = 2 ** 15
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_MAXMEM = 128 * 1024 * 1024


class EncryptionError(RuntimeError):
    """加密/解密失败。"""


class EncryptionUnavailable(EncryptionError):
    """当前环境缺少 SQLCipher 驱动。"""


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


def load_or_create_salt(db_path: str | Path) -> bytes:
    path = Path(db_path)
    salt_path = path.with_name(path.name + ".salt")
    if salt_path.exists():
        data = salt_path.read_bytes()
        if len(data) != SALT_SIZE:
            raise EncryptionError("盐文件损坏")
        return data
    salt = os.urandom(SALT_SIZE)
    salt_path.write_bytes(salt)
    try:
        os.chmod(salt_path, 0o600)
    except OSError:
        pass
    return salt


def encrypt_bytes(data: bytes, key: bytes) -> bytes:
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, data, BACKUP_AAD)
    return BACKUP_MAGIC + nonce + ciphertext


def decrypt_bytes(blob: bytes, key: bytes) -> bytes:
    if not blob.startswith(BACKUP_MAGIC):
        raise EncryptionError("备份文件格式不正确")
    body = blob[len(BACKUP_MAGIC):]
    nonce, ciphertext = body[:12], body[12:]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, BACKUP_AAD)
    except InvalidTag as exc:
        raise EncryptionError("备份文件解密失败：口令错误或文件已被篡改") from exc


def encrypt_file(src: str | Path, dst: str | Path, key: bytes) -> Path:
    data = Path(src).read_bytes()
    Path(dst).write_bytes(encrypt_bytes(data, key))
    return Path(dst)


def decrypt_file(src: str | Path, dst: str | Path, key: bytes) -> Path:
    data = decrypt_bytes(Path(src).read_bytes(), key)
    Path(dst).write_bytes(data)
    return Path(dst)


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
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, data, BACKUP_AAD)
    return BUNDLE_MAGIC + salt + nonce + ciphertext


def open_bytes(blob: bytes, passphrase: str) -> bytes:
    if not blob.startswith(BUNDLE_MAGIC):
        raise EncryptionError("备份文件格式不正确或不是本程序生成的备份")
    body = blob[len(BUNDLE_MAGIC):]
    salt, body = body[:SALT_SIZE], body[SALT_SIZE:]
    nonce, ciphertext = body[:12], body[12:]
    key = derive_key(passphrase, salt)
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, BACKUP_AAD)
    except InvalidTag as exc:
        raise EncryptionError("备份解密失败：口令错误或文件已被篡改") from exc
