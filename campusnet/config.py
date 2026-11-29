from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime, time as dtime
from pathlib import Path
from typing import Any

from . import paths
from .security import SecurityError, protect_text, unprotect_text


class ConfigError(ValueError):
    """配置内容不合法。"""


_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]?\d)$")
_CARRIERS = ("中国移动", "中国联通", "中国电信", "校园网", "自动识别")


def parse_clock(text: str, default: str = "00:00") -> dtime:
    text = (text or "").strip()
    match = _TIME_RE.match(text)
    if not match:
        match = _TIME_RE.match(default)
        if not match:
            return dtime(0, 0)
    return dtime(int(match.group(1)), int(match.group(2)))


def clock_text(value: str, default: str) -> str:
    parsed = parse_clock(value, default)
    return f"{parsed.hour:02d}:{parsed.minute:02d}"


@dataclass
class Settings:
    username: str = ""
    password_token: str = ""
    carrier: str = "中国移动"
    portal_url: str = ""
    auto_reconnect: bool = True
    auto_start: bool = False
    startup_login: bool = True
    quiet_enabled: bool = True
    quiet_start: str = "23:00"
    quiet_end: str = "08:00"
    check_interval: int = 30
    show_browser: bool = False
    minimize_on_close: bool = True
    custom_selectors: dict[str, str] = field(default_factory=dict)
    last_success: str = ""

    @property
    def has_password(self) -> bool:
        return bool(self.password_token)

    def set_password(self, password: str) -> None:
        self.password_token = protect_text(password) if password else ""

    def get_password(self) -> str:
        try:
            return unprotect_text(self.password_token)
        except SecurityError:
            raise

    def clone(self) -> "Settings":
        return replace(self, custom_selectors=dict(self.custom_selectors))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Settings":
        if not isinstance(data, dict):
            return cls()
        known = {item.name for item in fields(cls)}
        kwargs: dict[str, Any] = {}
        for name in known:
            if name not in data:
                continue
            value = data[name]
            if name == "custom_selectors":
                if isinstance(value, dict):
                    kwargs[name] = {
                        str(k): str(v)
                        for k, v in value.items()
                        if isinstance(k, str) and isinstance(v, str)
                    }
                continue
            if name in {"auto_reconnect", "auto_start", "startup_login", "quiet_enabled",
                        "show_browser", "minimize_on_close"}:
                if isinstance(value, bool):
                    kwargs[name] = value
                elif isinstance(value, (int, str)):
                    kwargs[name] = str(value).lower() in {"1", "true", "yes", "on"}
                continue
            if name == "check_interval":
                try:
                    kwargs[name] = max(10, min(600, int(value)))
                except (TypeError, ValueError):
                    pass
                continue
            if isinstance(value, str):
                kwargs[name] = value.strip()
        settings = cls(**kwargs)
        if settings.carrier not in _CARRIERS:
            settings.carrier = "中国移动"
        settings.quiet_start = clock_text(settings.quiet_start, "23:00")
        settings.quiet_end = clock_text(settings.quiet_end, "08:00")
        settings.check_interval = max(10, min(600, int(settings.check_interval)))
        return settings

    def validate(self, require_password: bool = True) -> None:
        if not self.username.strip():
            raise ConfigError("请填写学号 / 校园网账号。")
        if require_password and not self.password_token:
            raise ConfigError("请填写校园网密码。")
        if self.quiet_enabled:
            parse_clock(self.quiet_start, "23:00")
            parse_clock(self.quiet_end, "08:00")
        if not 10 <= int(self.check_interval) <= 600:
            raise ConfigError("检测间隔需在 10–600 秒之间。")


class ConfigStore:
    """线程安全的 JSON 配置存储。密码只以 DPAPI 密文形式落盘。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else paths.config_path()
        self._lock = threading.RLock()
        self._cache: Settings | None = None

    def load(self) -> Settings:
        with self._lock:
            if self._cache is not None:
                return self._cache.clone()
            if not self.path.exists():
                self._cache = Settings()
                return self._cache.clone()
            try:
                raw = self.path.read_text(encoding="utf-8")
                data = json.loads(raw)
                settings = Settings.from_dict(data)
            except Exception as exc:  # noqa: BLE001
                self._backup_bad_file()
                self._cache = Settings()
                raise ConfigError(f"配置文件损坏，已重置：{exc}") from exc
            self._cache = settings
            return settings.clone()

    def save(self, settings: Settings) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(settings.to_dict(), ensure_ascii=False, indent=2)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(payload + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
            self._cache = settings.clone()

    def update(self, **changes: Any) -> Settings:
        with self._lock:
            current = self.load()
            for key, value in changes.items():
                if hasattr(current, key):
                    setattr(current, key, value)
            self.save(current)
            return current.clone()

    def _backup_bad_file(self) -> None:
        if not self.path.exists():
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            os.replace(self.path, self.path.with_name(f"config.broken-{stamp}.json"))
        except OSError:
            pass


__all__ = [
    "ConfigError",
    "ConfigStore",
    "Settings",
    "clock_text",
    "parse_clock",
]
