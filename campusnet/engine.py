from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from .browser_login import BrowserLogin, BrowserOutcome, BrowserUnavailable
from .config import ConfigStore, Settings
from .network import ProbeResult, check_online, detect_portal, normalize_url, safe_url
from .security import SecurityError


@dataclass
class AuthResult:
    success: bool
    message: str
    portal_url: str = ""
    duration: float = 0.0
    outcome: BrowserOutcome | None = None
    detail: str = ""

    def as_dict(self) -> dict:
        return {
            "success": self.success,
            "message": self.message,
            "portal_url": self.portal_url,
            "duration": round(self.duration, 1),
            "detail": self.detail,
        }


class AuthEngine:
    """串行执行认证，防止手动登录和自动重连同时开两个浏览器。"""

    def __init__(
        self,
        store: ConfigStore,
        logger: logging.Logger | None = None,
        online_check: Callable[[], ProbeResult] = check_online,
        browser_factory: Callable[..., BrowserLogin] = BrowserLogin,
    ) -> None:
        self.store = store
        self.log = logger or logging.getLogger("campusnet.auth")
        self._online_check = online_check
        self._browser_factory = browser_factory
        self._lock = threading.RLock()

    def login(
        self,
        settings: Settings | None = None,
        portal_url: str | None = None,
        manual: bool = False,
    ) -> AuthResult:
        started = time.perf_counter()
        with self._lock:
            settings = settings or self.store.load()
            mode = "手动" if manual else "自动"
            if not settings.username:
                return AuthResult(False, "请先填写学号/账号。")
            try:
                password = settings.get_password()
            except SecurityError as exc:
                return AuthResult(False, str(exc))
            if not password:
                return AuthResult(False, "请先填写校园网密码。")

            probe = self._safe_probe()
            if probe.online:
                return AuthResult(
                    True,
                    "当前已经联网，无需认证。",
                    portal_url=probe.portal_url or settings.portal_url,
                    duration=time.perf_counter() - started,
                )

            candidates: list[str] = []
            for value in (portal_url, probe.portal_url, settings.portal_url):
                url = normalize_url(value or "")
                if url and url not in candidates:
                    candidates.append(url)

            if not candidates:
                detected = detect_portal(settings.portal_url)
                if detected.online:
                    return AuthResult(True, "当前已经联网，无需认证。")
                if detected.portal_url:
                    candidates.append(detected.portal_url)
                    self.log.info("自动检测到认证页：%s", safe_url(detected.portal_url))

            if not candidates:
                return AuthResult(
                    False,
                    "没有找到认证页地址。请点“自动检测”，或在认证页地址里手动粘贴网址。",
                    duration=time.perf_counter() - started,
                )

            last_outcome: BrowserOutcome | None = None
            for index, url in enumerate(candidates[:2]):
                self.log.info("%s认证：%s", mode, safe_url(url))
                try:
                    browser = self._browser_factory(settings, self.log)
                    outcome = browser.run(url)
                except BrowserUnavailable as exc:
                    return AuthResult(
                        False,
                        str(exc),
                        portal_url=url,
                        duration=time.perf_counter() - started,
                    )
                except Exception as exc:  # noqa: BLE001
                    self.log.exception("认证过程异常")
                    return AuthResult(
                        False,
                        f"认证过程异常：{str(exc)[:300]}",
                        portal_url=url,
                        duration=time.perf_counter() - started,
                    )
                last_outcome = outcome
                if outcome.message:
                    self.log.info("浏览器结果：%s", outcome.message)
                if outcome.submitted or outcome.ok:
                    break
                if outcome.needs_manual:
                    break
                # 地址打不开 / 没有表单时，换下一个候选地址再试。
                if index + 1 < len(candidates) and any(
                    token in outcome.message for token in ("打不开", "没有找到", "加载")
                ):
                    self.log.info("当前地址不可用，尝试下一个候选地址。")
                    continue
                break

            if last_outcome is None:
                return AuthResult(False, "认证未执行。", duration=time.perf_counter() - started)

            if last_outcome.needs_manual:
                return AuthResult(
                    False,
                    last_outcome.message,
                    portal_url=candidates[0],
                    duration=time.perf_counter() - started,
                    outcome=last_outcome,
                    detail="需要人工完成验证码或页面操作",
                )

            if not (last_outcome.submitted or last_outcome.ok):
                return AuthResult(
                    False,
                    last_outcome.message,
                    portal_url=candidates[0],
                    duration=time.perf_counter() - started,
                    outcome=last_outcome,
                )

            self.log.info("已提交认证，正在确认网络连通……")
            verified = self._wait_online(timeout=24)
            if verified.online:
                self._remember_success(candidates[0])
                duration = time.perf_counter() - started
                self.log.info("认证成功，用时 %.1f 秒。", duration)
                return AuthResult(
                    True,
                    "认证成功，网络已连通。",
                    portal_url=candidates[0],
                    duration=duration,
                    outcome=last_outcome,
                )

            message = "已提交认证，但网络仍未连通。"
            if last_outcome.message and last_outcome.message != "已提交认证，等待网络连通。":
                message += last_outcome.message
            message += " 请检查账号、密码、运营商，或点“打开认证页”手动观察。"
            return AuthResult(
                False,
                message,
                portal_url=candidates[0],
                duration=time.perf_counter() - started,
                outcome=last_outcome,
                detail="提交后连通性验证失败",
            )

    def _safe_probe(self) -> ProbeResult:
        try:
            return self._online_check()
        except Exception as exc:  # noqa: BLE001
            self.log.warning("联网检测失败：%s", str(exc)[:160])
            return ProbeResult(False, detail="联网检测失败")

    def _wait_online(self, timeout: float = 24) -> ProbeResult:
        deadline = time.monotonic() + timeout
        last = ProbeResult(False, detail="尚未检测")
        while time.monotonic() < deadline:
            time.sleep(1.2)
            last = self._safe_probe()
            if last.online:
                return last
        return last

    def _remember_success(self, portal_url: str) -> None:
        try:
            self.store.update(
                portal_url=portal_url,
                last_success=datetime.now().isoformat(timespec="seconds"),
            )
        except Exception as exc:  # noqa: BLE001
            self.log.warning("保存成功状态失败：%s", str(exc)[:160])


__all__ = ["AuthEngine", "AuthResult"]
