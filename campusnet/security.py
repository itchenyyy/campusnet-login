from __future__ import annotations

import base64
import ctypes
import sys
from ctypes import wintypes


class SecurityError(RuntimeError):
    """凭据加解密失败。"""


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data, len(data))
    blob = _DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    return blob, buffer


def _crypt32():
    if sys.platform != "win32":
        raise SecurityError("此程序仅支持 Windows 的 DPAPI 凭据加密。")
    return ctypes.WinDLL("crypt32", use_last_error=True)


def _kernel32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def protect_text(text: str) -> str:
    """使用当前 Windows 用户的 DPAPI 加密，返回可写入 JSON 的 base64。"""
    if not text:
        return ""
    blob_in, _keep_in = _blob(text.encode("utf-8"))
    blob_out = _DATA_BLOB()
    crypt32 = _crypt32()
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    ok = crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "CampusNetLogin",
        None,
        None,
        None,
        0x1,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(blob_out),
    )
    if not ok:
        raise SecurityError(f"CryptProtectData 失败，错误码 {ctypes.get_last_error()}")
    try:
        raw = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        return base64.b64encode(raw).decode("ascii")
    finally:
        _kernel32().LocalFree(blob_out.pbData)


def unprotect_text(token: str) -> str:
    """解密 DPAPI 凭据；只有同一 Windows 用户能解开。"""
    if not token:
        return ""
    try:
        raw = base64.b64decode(token.encode("ascii"), validate=True)
    except Exception as exc:  # noqa: BLE001
        raise SecurityError("保存的密码格式无效。") from exc

    blob_in, _keep_in = _blob(raw)
    blob_out = _DATA_BLOB()
    crypt32 = _crypt32()
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0x1,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise SecurityError(
            "无法解密保存的密码（可能换了 Windows 用户或电脑），请重新输入密码。"
        )
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData).decode("utf-8")
    finally:
        _kernel32().LocalFree(blob_out.pbData)


def mask_secret(text: str) -> str:
    if not text:
        return ""
    if len(text) <= 2:
        return "*" * len(text)
    return text[0] + "*" * (len(text) - 2) + text[-1]
