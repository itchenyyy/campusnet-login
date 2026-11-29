from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, time as dtime, timedelta
from typing import Callable

from .config import ConfigStore, Settings, parse_clock
from .engine import AuthEngine
from .network import ProbeResult, check_online


@dataclass
class RuntimeStatus:
    state: str
    text: str
    detail: str = ""


def in_quiet(dt: datetime, settings: Settings) -> bool:
    if not settings.quiet_enabled:
        return False
    start = parse_clock(settings.quiet_start, "23:00")
    end = parse_clock(settings.quiet_end, "08:00")
    if start == end:
        return False
    now = dt.time()
    if start < end:
        return start <= now < end
    return now >= start or now < end


def seconds_until_quiet_end(dt: datetime, settings: Settings) -> float:
    if not in_quiet(dt, settings):
        return 0.0
    end = parse_clock(settings.quiet_end, "08:00")
    candidate = dt.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
    if candidate <= dt:
        candidate += timedelta(days=1)
    return max(1.0, (candidate - dt).total_seconds())


class Monitor(threading.Thread):
    """后台守护线程：检测连通性、夜间休眠、断线重连。"""

    def __init__(
        self,
        engine: AuthEngine,
        store: ConfigStore,
        on_status: Callable[[RuntimeStatus], None],
        logger: logging.Logger | None = None,
        online_check: Callable[[], ProbeResult] = check_online,
        now_func: Callable[[], datetime] = datetime.now,
    ) -> None:
        super().__init__(name="campusnet-monitor", daemon=True)
        self.engine = engine
        self.store = store
        self.on_status = on_status
        self.log = logger or logging.getLogger("campusnet.monitor")
        self._online_check = online_check
        self._now = now_func
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._armed = True
        self._manual_hold = False
        self._last_state = ""

    def set_armed(self, armed: bool) -> None:
        self._armed = bool(armed)

    def hold_for_manual(self) -> None:
        """遇到验证码或短信验证时暂停自动重试，等待用户手动登录。"""
        self._manual_hold = True

    def clear_manual_hold(self) -> None:
        """用户主动开始手动登录时解除人工等待。"""
        self._manual_hold = False

    def is_manual_hold(self) -> bool:
        return self._manual_hold

    def is_armed(self) -> bool:
        return self._armed

    def wake(self) -> None:
        self._wake_event.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()

    def run(self) -> None:
        settings = self.store.load()
        self._armed = bool(settings.startup_login)
        failures = 0
        next_try = 0.0
        while not self._stop_event.is_set():
            try:
                settings = self.store.load()
            except Exception as exc:  # noqa: BLE001
                self._emit("error", "配置读取失败", str(exc)[:160])
                self._wait(10)
                continue

            if not settings.username or not settings.password_token:
                self._emit("setup", "等待配置", "请先填写学号、密码，再开始自动认证")
                self._wait(10)
                continue

            now = self._now()
            if in_quiet(now, settings):
                wait_seconds = seconds_until_quiet_end(now, settings)
                self._emit(
                    "quiet",
                    "夜间免打扰",
                    f"{settings.quiet_start}–{settings.quiet_end} 不尝试认证，{settings.quiet_end} 自动恢复",
                )
                self._wait(min(wait_seconds, 60))
                continue

            probe = self._safe_probe()
            if probe.online:
                failures = 0
                next_try = 0.0
                self._manual_hold = False
                self._emit("online", "已联网", probe.detail or "网络连接正常")
                self._wait(settings.check_interval)
                continue

            if not settings.auto_reconnect:
                self._emit("paused", "自动重连已关闭", "仍会显示网络状态，可在设置中开启")
                self._wait(max(15, settings.check_interval))
                continue

            if self._manual_hold:
                self._emit(
                    "manual",
                    "等待人工验证",
                    "认证页需要验证码或短信验证，请点“立即登录”手动完成。",
                )
                self._wait(max(30, settings.check_interval))
                continue

            if not self._armed:
                self._emit(
                    "paused",
                    "等待首次登录",
                    "启动自动登录未启用，点“立即登录”后会开始自动重连",
                )
                self._wait(max(10, settings.check_interval))
                continue

            if time.monotonic() < next_try:
                remain = int(next_try - time.monotonic())
                self._emit("retry", "等待重试", f"上次认证未成功，约 {remain} 秒后重试")
                self._wait(min(remain, 5))
                continue

            self._emit("authenticating", "正在认证", "检测到未联网，正在打开认证页……")
            result = self.engine.login(settings, probe.portal_url)
            if result.success:
                failures = 0
                next_try = 0.0
                self._emit("online", "已联网", result.message)
                self._wait(settings.check_interval)
            else:
                failures += 1
                delay = min(30 * (2 ** (failures - 1)), 300)
                next_try = time.monotonic() + delay
                self.log.warning("自动认证失败（第 %s 次）：%s", failures, result.message)
                if result.outcome is not None and result.outcome.needs_manual:
                    self._manual_hold = True
                    self._emit("manual", "需要人工验证", result.message)
                    self._wait(max(30, delay))
                    continue
                self._emit(
                    "error",
                    "认证未成功",
                    f"{result.message}（{delay} 秒后重试）",
                )
                self._wait(min(delay, 10))

        self._emit("paused", "已停止", "自动认证已退出")

    def _safe_probe(self) -> ProbeResult:
        try:
            return self._online_check()
        except Exception as exc:  # noqa: BLE001
            self.log.warning("联网检测异常：%s", str(exc)[:160])
            return ProbeResult(False, detail="联网检测异常")

    def _emit(self, state: str, text: str, detail: str = "") -> None:
        if state != self._last_state:
            self.log.info("%s：%s", text, detail)
            self._last_state = state
        try:
            self.on_status(RuntimeStatus(state, text, detail))
        except Exception:
            pass

    def _wait(self, seconds: float) -> None:
        deadline = time.monotonic() + max(0.0, seconds)
        while not self._stop_event.is_set():
            remain = deadline - time.monotonic()
            if remain <= 0:
                return
            if self._wake_event.wait(min(remain, 1.0)):
                self._wake_event.clear()
                return


def quiet_summary(settings: Settings) -> str:
    if not settings.quiet_enabled:
        return "未启用"
    return f"{settings.quiet_start}–{settings.quiet_end}"


__all__ = [
    "Monitor",
    "RuntimeStatus",
    "in_quiet",
    "quiet_summary",
    "seconds_until_quiet_end",
]
