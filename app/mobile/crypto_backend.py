"""加密后端适配层。

桌面/服务器环境使用 `cryptography`；Android（python-for-android）上通常用
`pycryptodome`，两者在本模块内被统一为 seal/unseal 两个函数。

统一格式：``nonce(12) || ciphertext || tag(16)``
（cryptography 的 AESGCM 本身就把 tag 追加在密文后，格式天然一致）
"""

from __future__ import annotations

import hashlib
import os

NONCE_SIZE = 12
TAG_SIZE = 16
KEY_SIZE = 32
PBKDF2_ITERATIONS = 200_000

_BACKEND = ""


try:  # pragma: no cover - 取决于运行环境
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    _BACKEND = "cryptography"

    def _raw_encrypt(key: bytes, nonce: bytes, data: bytes, aad: bytes) -> bytes:
        return AESGCM(key).encrypt(nonce, data, aad)

    def _raw_decrypt(key: bytes, nonce: bytes, body: bytes, aad: bytes) -> bytes:
        return AESGCM(key).decrypt(nonce, body, aad)

except ImportError:  # pragma: no cover
    try:
        from Crypto.Cipher import AES

        _BACKEND = "pycryptodome"

        def _raw_encrypt(key: bytes, nonce: bytes, data: bytes, aad: bytes) -> bytes:
            cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
            cipher.update(aad)
            ciphertext, tag = cipher.encrypt_and_digest(data)
            return ciphertext + tag

        def _raw_decrypt(key: bytes, nonce: bytes, body: bytes, aad: bytes) -> bytes:
            ciphertext, tag = body[:-TAG_SIZE], body[-TAG_SIZE:]
            cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
            cipher.update(aad)
            return cipher.decrypt_and_verify(ciphertext, tag)

    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "缺少 AES-GCM 实现，请安装 cryptography 或 pycryptodome"
        ) from exc


def backend_name() -> str:
    return _BACKEND


def derive_key(passphrase: str, salt: bytes, iterations: int = PBKDF2_ITERATIONS) -> bytes:
    if not passphrase:
        raise ValueError("口令不能为空")
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations, dklen=KEY_SIZE)


def new_salt() -> bytes:
    return os.urandom(16)


def seal(key: bytes, plaintext: bytes, aad: bytes = b"") -> bytes:
    nonce = os.urandom(NONCE_SIZE)
    return nonce + _raw_encrypt(key, nonce, plaintext, aad)


def unseal(key: bytes, blob: bytes, aad: bytes = b"") -> bytes:
    if len(blob) < NONCE_SIZE + TAG_SIZE:
        raise ValueError("密文长度不足")
    nonce, body = blob[:NONCE_SIZE], blob[NONCE_SIZE:]
    return _raw_decrypt(key, nonce, body, aad)
