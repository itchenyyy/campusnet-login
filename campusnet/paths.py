from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_TITLE

APP_NAME = "CampusNetLogin"


def app_dir() -> Path:
    """程序所在目录（源码运行或打包后都适用）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_path(name: str) -> Path:
    # PyInstaller 把 --add-data 放在 _MEIPASS（one-dir 时通常是 _internal）。
    base = Path(getattr(sys, "_MEIPASS", app_dir()))
    return base / "assets" / name


def is_portable() -> bool:
    """程序目录存在 portable.flag 时，配置和日志放在程序目录的 data 下。"""
    return (app_dir() / "portable.flag").is_file()


def data_dir() -> Path:
    # 便携/测试模式：显式指定数据目录，不污染当前 Windows 用户的 APPDATA。
    override = os.environ.get("CAMPUSNET_DATA_DIR")
    if override:
        path = Path(override).expanduser()
    elif is_portable():
        path = app_dir() / "data"
    else:
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        if base:
            path = Path(base) / APP_NAME
        else:
            path = Path.home() / f".{APP_NAME}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    return data_dir() / "config.json"


def show_request_path() -> Path:
    return data_dir() / "show.request"


def log_file_path() -> Path:
    return log_dir() / "app.log"


def icon_path() -> Path:
    return resource_path("icon.ico")


__all__ = [
    "APP_NAME",
    "APP_TITLE",
    "app_dir",
    "resource_path",
    "is_portable",
    "data_dir",
    "log_dir",
    "config_path",
    "show_request_path",
    "log_file_path",
    "icon_path",
]
