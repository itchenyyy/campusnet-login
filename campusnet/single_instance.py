from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

from . import paths


class SingleInstance:
    """用 Windows 命名互斥量保证单实例，用文件请求唤起已有窗口。"""

    MUTEX_NAME = "Local\\CampusNetLogin_SingleInstance"

    def __init__(self) -> None:
        self._handle: int | None = None
        self.acquired = False

    def acquire(self) -> bool:
        if sys.platform != "win32":
            self.acquired = True
            return True
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel32.CreateMutexW(None, False, self.MUTEX_NAME)
        last_error = ctypes.get_last_error()
        if not handle:
            # 互斥量不可用时不让程序完全打不开。
            self.acquired = True
            return True
        if last_error == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            self.acquired = False
            return False
        self._handle = handle
        self.acquired = True
        return True

    def release(self) -> None:
        if self._handle and sys.platform == "win32":
            try:
                ctypes.WinDLL("kernel32").CloseHandle(self._handle)
            except Exception:
                pass
        self._handle = None
        self.acquired = False

    @staticmethod
    def request_show() -> None:
        try:
            paths.show_request_path().write_text(str(time.time()), encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def consume_show_request() -> bool:
        path = paths.show_request_path()
        if not path.exists():
            return False
        try:
            path.unlink()
        except OSError:
            pass
        return True


__all__ = ["SingleInstance"]
