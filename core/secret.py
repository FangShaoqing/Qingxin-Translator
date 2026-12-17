"""
Qingxin Translator - Secret Manager
API Key 加密存储（Windows DPAPI）

用 ctypes 调 crypt32.dll 的 CryptProtectData / CryptUnprotectData：
- 加密结果绑定当前 Windows 用户 + 机器
- 不引入 pywin32 依赖
- 备份恢复后跨机器无法解密 → 由调用方提示重新输入
"""

import base64
import ctypes
import ctypes.wintypes as wintypes
import os
from typing import Optional

from core.logger import log

PBKDF2_ITERATIONS = 200_000
_PORTABLE_PREFIX = "pbgcm1:"

# CryptProtectData 标志
CRYPTPROTECT_UI_FORBIDDEN = 0x1


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]


def _blob_from_bytes(data: bytes) -> DATA_BLOB:
    """构造 DATA_BLOB（pbData 指向字节缓冲区）"""
    buf = ctypes.create_string_buffer(data, len(data))
    blob = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.c_void_p))
    return blob


def _bytes_from_blob(blob: DATA_BLOB) -> bytes:
    """从 DATA_BLOB 读取字节"""
    if blob.cbData == 0 or not blob.pbData:
        return b""
    return ctypes.string_at(blob.pbData, blob.cbData)


def _free_blob(blob: DATA_BLOB):
    """释放 DPAPI 分配的缓冲区（LocalFree）"""
    if blob.pbData:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LocalFree.restype = ctypes.c_void_p
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(ctypes.cast(blob.pbData, ctypes.c_void_p))


def encrypt(plain_text: str) -> str:
    """用 DPAPI 加密文本，返回 base64 字符串（空输入返回空）"""
    if not plain_text:
        return ""
    try:
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(DATA_BLOB),
            wintypes.LPCWSTR,
            ctypes.POINTER(DATA_BLOB),
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(DATA_BLOB),
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL

        data_in = _blob_from_bytes(plain_text.encode("utf-8"))
        data_out = DATA_BLOB()
        ok = crypt32.CryptProtectData(
            ctypes.byref(data_in),
            None, None, None, None,
            CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(data_out),
        )
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        result = base64.b64encode(_bytes_from_blob(data_out)).decode("ascii")
        _free_blob(data_out)
        return result
    except Exception as e:
        log.error(f"DPAPI encrypt failed: {e}")
        return ""


def decrypt(encoded: str) -> Optional[str]:
    """解密 DPAPI base64 字符串；失败返回 None（如跨机器无法解密）"""
    if not encoded:
        return None
    try:
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(DATA_BLOB),
            ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(DATA_BLOB),
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(DATA_BLOB),
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL

        raw = base64.b64decode(encoded)
        data_in = _blob_from_bytes(raw)
        data_out = DATA_BLOB()
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(data_in),
            None, None, None, None,
            CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(data_out),
        )
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        result = _bytes_from_blob(data_out).decode("utf-8", errors="ignore")
        _free_blob(data_out)
        return result
    except Exception as e:
        log.warning(f"DPAPI decrypt failed: {e}")
        return None


def encrypt_with_password(plain_text: str, password: str) -> str:
    """用备份密码加密文本（PBKDF2-SHA256 + AES-256-GCM），返回可跨机迁移的字符串。"""
    if not plain_text:
        return ""
    if not password:
        raise ValueError("备份密码不能为空")
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    salt = os.urandom(16)
    nonce = os.urandom(12)
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=32, salt=salt,
        iterations=PBKDF2_ITERATIONS,
    )
    key = kdf.derive(password.encode("utf-8"))
    ciphertext = AESGCM(key).encrypt(nonce, plain_text.encode("utf-8"), None)
    blob = base64.b64encode(salt + nonce + ciphertext).decode("ascii")
    return _PORTABLE_PREFIX + blob


def decrypt_with_password(token: str, password: str) -> Optional[str]:
    """解密备份密码加密的字符串；密码错误或格式不符返回 None。"""
    if not token or not isinstance(token, str) or not token.startswith(_PORTABLE_PREFIX):
        return None
    if not password:
        return None
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

        raw = base64.b64decode(token[len(_PORTABLE_PREFIX):])
        if len(raw) < 16 + 12 + 16:
            return None
        salt, nonce, ciphertext = raw[:16], raw[16:28], raw[28:]
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(), length=32, salt=salt,
            iterations=PBKDF2_ITERATIONS,
        )
        key = kdf.derive(password.encode("utf-8"))
        plain = AESGCM(key).decrypt(nonce, ciphertext, None)
        return plain.decode("utf-8")
    except Exception:
        return None


def is_password_encrypted(token: str) -> bool:
    return isinstance(token, str) and token.startswith(_PORTABLE_PREFIX)
