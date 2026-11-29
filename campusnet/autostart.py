from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from . import APP_TITLE, paths

SHORTCUT_NAME = "校园网自动认证.lnk"
VBS_NAME = "校园网自动认证.vbs"
CMD_NAME = "校园网自动认证.cmd"
CREATE_NO_WINDOW = 0x08000000


class AutoStartError(RuntimeError):
    pass


def startup_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise AutoStartError("找不到 APPDATA，无法定位启动文件夹。")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def desktop_dir() -> Path:
    return Path.home() / "Desktop"


def _pythonw() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    candidate = Path(sys.executable).resolve().with_name("pythonw.exe")
    return candidate if candidate.exists() else Path(sys.executable).resolve()


def launch_parts() -> tuple[str, str]:
    """返回 (可执行文件, 命令行参数)。"""
    app = paths.app_dir() / "app.py"
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve()), "--background"
    return str(_pythonw()), f'"{app}" --background'


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _run_powershell(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            script,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
        timeout=30,
    )


def _create_shortcut(link_path: Path) -> None:
    target, args = launch_parts()
    icon = paths.icon_path()
    script = f"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut({_ps_quote(str(link_path))})
$shortcut.TargetPath = {_ps_quote(target)}
$shortcut.Arguments = {_ps_quote(args)}
$shortcut.WorkingDirectory = {_ps_quote(str(paths.app_dir()))}
$shortcut.IconLocation = {_ps_quote(str(icon) if icon.exists() else target)}
$shortcut.Description = {_ps_quote(APP_TITLE)}
$shortcut.WindowStyle = 7
$shortcut.Save()
"""
    result = _run_powershell(script)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise AutoStartError(f"创建快捷方式失败：{detail[:300]}")


def _create_vbs_fallback(startup: Path) -> None:
    target, args = launch_parts()
    # VBS 作为无 PowerShell / COM 被拦截时的兜底；0 表示隐藏窗口。
    command = f'"{target}" {args}'.replace('"', '""')
    content = (
        'Set shell = CreateObject("WScript.Shell")\r\n'
        f'shell.Run "{command}", 0, False\r\n'
    )
    (startup / VBS_NAME).write_text(content, encoding="mbcs", errors="replace")


def enable() -> None:
    startup = startup_dir()
    startup.mkdir(parents=True, exist_ok=True)
    link = startup / SHORTCUT_NAME
    try:
        _create_shortcut(link)
    except Exception:
        _create_vbs_fallback(startup)
    if not is_enabled():
        raise AutoStartError("未能创建开机启动项，请检查启动文件夹权限。")


def disable() -> None:
    startup = startup_dir()
    for name in (SHORTCUT_NAME, VBS_NAME, CMD_NAME):
        try:
            (startup / name).unlink(missing_ok=True)
        except OSError:
            pass


def is_enabled() -> bool:
    try:
        startup = startup_dir()
    except AutoStartError:
        return False
    return any((startup / name).exists() for name in (SHORTCUT_NAME, VBS_NAME, CMD_NAME))


def create_desktop_shortcut() -> Path:
    desktop = desktop_dir()
    desktop.mkdir(parents=True, exist_ok=True)
    link = desktop / "校园网一键认证.lnk"
    _create_shortcut(link)
    return link


def open_startup_folder() -> None:
    path = startup_dir()
    path.mkdir(parents=True, exist_ok=True)
    os.startfile(path)  # type: ignore[attr-defined]


__all__ = [
    "AutoStartError",
    "create_desktop_shortcut",
    "desktop_dir",
    "disable",
    "enable",
    "is_enabled",
    "open_startup_folder",
    "startup_dir",
]
