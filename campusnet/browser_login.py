from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import paths
from .config import Settings
from .network import normalize_url, safe_url

try:  # Playwright 是可选的，缺少时给出可操作的错误而不是让整个程序打不开
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from playwright.sync_api import sync_playwright
except Exception:  # noqa: BLE001
    sync_playwright = None  # type: ignore[assignment]
    PlaywrightError = Exception  # type: ignore[assignment,misc]
    PlaywrightTimeoutError = Exception  # type: ignore[assignment,misc]


class BrowserUnavailable(RuntimeError):
    pass


@dataclass
class BrowserOutcome:
    ok: bool
    message: str
    submitted: bool = False
    needs_manual: bool = False
    captcha: bool = False
    page_text: str = ""
    screenshot: str = ""
    html_dump: str = ""
    details: dict = field(default_factory=dict)


SUCCESS_WORDS = ("登录成功", "认证成功", "已登录", "已连接", "注销", "退出登录")
ERROR_PHRASES = (
    "密码错误",
    "账号或密码错误",
    "用户名或密码",
    "账号不存在",
    "用户名不存在",
    "认证失败",
    "登录失败",
    "连接失败",
    "余额不足",
    "已欠费",
    "验证码错误",
    "请选择运营商",
    "请选择服务",
)


def _text_of(page, limit: int = 5000) -> str:
    try:
        return (page.locator("body").inner_text(timeout=2500) or "")[:limit]
    except Exception:
        try:
            return (page.content() or "")[:limit]
        except Exception:
            return ""


def _short_line(text: str, limit: int = 140) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line[:limit]
    return (text or "").strip()[:limit]


class BrowserLogin:
    """用真实 Edge 浏览器完成网页认证。

    不猜测各学校接口，而是像人一样打开认证页、填学号/密码、选运营商、
    点登录。这样能兼容深澜、锐捷、Dr.COM 等大多数网页认证。
    """

    def __init__(
        self,
        settings: Settings,
        logger: logging.Logger | None = None,
        headless: bool | None = None,
    ) -> None:
        self.settings = settings
        self.log = logger or logging.getLogger("campusnet.browser")
        if headless is None:
            headless = not settings.show_browser
        self.headless = headless
        self._last_dir = paths.log_dir()

    def run(self, portal_url: str | None = None) -> BrowserOutcome:
        if sync_playwright is None:
            raise BrowserUnavailable(
                "未安装 Playwright。请先运行“安装依赖.bat”，或执行：\n"
                "python -m pip install playwright"
            )
        url = normalize_url(portal_url or self.settings.portal_url)
        if not url:
            return BrowserOutcome(False, "没有认证页地址，请先自动检测或手动填写。")

        self.log.info("打开认证页：%s", safe_url(url))
        self.log.info("浏览器模式：%s", "可见窗口" if not self.headless else "后台无界面")
        started = time.time()
        browser = None
        context = None
        page = None
        try:
            with sync_playwright() as playwright:
                browser = self._launch(playwright)
                context = browser.new_context(
                    ignore_https_errors=True,
                    locale="zh-CN",
                    timezone_id="Asia/Shanghai",
                    viewport={"width": 1280, "height": 850},
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0"
                    ),
                )
                context.set_default_timeout(5000)
                page = context.new_page()
                page.on("dialog", lambda dialog: self._accept_dialog(dialog))

                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
                except Exception as exc:  # noqa: BLE001
                    self.log.warning("认证页加载未完全完成：%s", str(exc)[:160])
                page.wait_for_timeout(1200)

                frame = self._find_login_frame(page, timeout=22)
                text = _text_of(page)
                if frame is None:
                    if self._looks_logged_in(text):
                        self.log.info("页面显示已登录状态。")
                        return BrowserOutcome(
                            True,
                            "页面显示已登录/已连接。",
                            submitted=False,
                            page_text=text,
                        )
                    if self._detect_captcha(page):
                        return self._manual_result(
                            page,
                            "认证页需要验证码，自动登录无法完成，请手动登录一次。",
                            captcha=True,
                        )
                    shot, dump = self._save_debug(page, "no_form")
                    return BrowserOutcome(
                        False,
                        "没有找到登录表单。可勾选“显示浏览器窗口”观察页面，"
                        "或在高级设置里填写自定义选择器。",
                        page_text=text,
                        screenshot=shot,
                        html_dump=dump,
                    )

                if self._detect_captcha(page):
                    return self._manual_result(
                        page,
                        "认证页需要验证码，已停止自动提交，请手动完成。",
                        captcha=True,
                    )

                if not self._fill_username(frame):
                    shot, dump = self._save_debug(page, "no_username")
                    return BrowserOutcome(
                        False,
                        "找到了密码框，但没有找到学号/账号输入框，请设置自定义选择器。",
                        page_text=text,
                        screenshot=shot,
                        html_dump=dump,
                    )
                if not self._fill_password(frame):
                    shot, dump = self._save_debug(page, "no_password")
                    return BrowserOutcome(
                        False,
                        "没有找到密码输入框，请设置自定义选择器。",
                        page_text=text,
                        screenshot=shot,
                        html_dump=dump,
                    )

                self._select_carrier(frame)
                self._check_agreement(frame)
                submitted = self._submit(frame)
                if not submitted:
                    shot, dump = self._save_debug(page, "no_submit")
                    return BrowserOutcome(
                        False,
                        "已填写账号密码，但没有找到“登录/认证”按钮，请设置自定义选择器。",
                        page_text=text,
                        screenshot=shot,
                        html_dump=dump,
                    )

                page.wait_for_timeout(2200)
                try:
                    page.wait_for_load_state("networkidle", timeout=6000)
                except Exception:
                    pass
                page.wait_for_timeout(800)
                text = _text_of(page)
                error = self._error_message(text)
                if error:
                    shot, dump = self._save_debug(page, "login_error")
                    return BrowserOutcome(
                        False,
                        f"认证页返回：{error}",
                        submitted=True,
                        page_text=text,
                        screenshot=shot,
                        html_dump=dump,
                    )
                if self._looks_logged_in(text):
                    return BrowserOutcome(
                        True,
                        "认证页显示登录成功。",
                        submitted=True,
                        page_text=text,
                        details={"elapsed": round(time.time() - started, 1)},
                    )
                shot, dump = self._save_debug(page, "after_submit")
                return BrowserOutcome(
                    True,
                    "已提交认证，等待网络连通。",
                    submitted=True,
                    page_text=text,
                    screenshot=shot,
                    html_dump=dump,
                    details={"elapsed": round(time.time() - started, 1)},
                )
        except BrowserUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            if "Executable doesn't exist" in message or "channel" in message.lower():
                raise BrowserUnavailable(
                    "无法启动 Edge 浏览器。请确认系统已安装 Microsoft Edge；"
                    "或在命令行执行 playwright install chromium。\n"
                    f"原始错误：{message[:300]}"
                ) from exc
            self.log.exception("浏览器认证出现异常")
            return BrowserOutcome(False, f"浏览器认证异常：{message[:300]}")
        finally:
            try:
                if context is not None:
                    context.close()
            except Exception:
                pass
            try:
                if browser is not None:
                    browser.close()
            except Exception:
                pass

    def _launch(self, playwright):
        args = [
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=msEdgeSidebarV2",
        ]
        errors: list[str] = []
        for kwargs in (
            {"channel": "msedge", "headless": self.headless, "args": args},
            {"headless": self.headless, "args": args},
        ):
            try:
                return playwright.chromium.launch(timeout=35000, **kwargs)
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc)[:200])
        raise BrowserUnavailable(
            "启动浏览器失败。请确认已安装 Microsoft Edge，或执行 "
            "playwright install chromium。\n" + " | ".join(errors)
        )

    @staticmethod
    def _accept_dialog(dialog) -> None:
        try:
            dialog.accept()
        except Exception:
            pass

    def _find_login_frame(self, page, timeout: int = 20):
        deadline = time.time() + timeout
        while time.time() < deadline:
            for frame in page.frames:
                try:
                    locator = frame.locator("input[type=password]")
                    if locator.count() and locator.first.is_visible():
                        return frame
                except Exception:
                    continue
            try:
                page.wait_for_timeout(500)
            except Exception:
                break
        return None

    def _fill_username(self, frame) -> bool:
        custom = (self.settings.custom_selectors or {}).get("username", "").strip()
        if custom and self._fill_selector(frame, custom, self.settings.username):
            self.log.info("已填写学号/账号（自定义选择器）。")
            return True
        marked = False
        try:
            marked = bool(
                frame.evaluate(
                    """
                    () => {
                      const visible = (el) => {
                        if (!el || el.disabled || el.readOnly) return false;
                        const s = getComputedStyle(el);
                        const r = el.getBoundingClientRect();
                        return s.display !== 'none' && s.visibility !== 'hidden'
                          && r.width > 3 && r.height > 3;
                      };
                      const pwd = [...document.querySelectorAll('input[type=password]')].find(visible);
                      if (!pwd) return false;
                      const form = pwd.form || document;
                      const bad = new Set(['password','hidden','submit','button','checkbox','radio','file','image','reset']);
                      const cands = [...form.querySelectorAll('input')].filter(el =>
                        visible(el) && !bad.has((el.type || 'text').toLowerCase())
                      );
                      const attrs = (el) => [
                        el.name, el.id, el.placeholder,
                        el.getAttribute('aria-label'), el.getAttribute('autocomplete'),
                        el.className
                      ].join(' ').toLowerCase();
                      let best = null, bestScore = -999;
                      for (const el of cands) {
                        const a = attrs(el);
                        let score = 0;
                        if ((el.autocomplete || '').toLowerCase() === 'username') score += 90;
                        if (/user|account|login|学号|账号|帐号|工号|手机|phone/.test(a)) score += 55;
                        if (el.type === 'tel' || el.type === 'number') score += 15;
                        if (/search|captcha|code|验证码|搜索|查询/.test(a)) score -= 120;
                        if (el.value) score += 4;
                        if (score > bestScore) { bestScore = score; best = el; }
                      }
                      if (!best) {
                        const before = cands.filter(el =>
                          el.compareDocumentPosition(pwd) & Node.DOCUMENT_POSITION_FOLLOWING
                        );
                        best = before.length ? before[before.length - 1] : cands[0];
                      }
                      if (!best) return false;
                      best.setAttribute('data-cnl-user', '1');
                      return true;
                    }
                    """
                )
            )
        except Exception as exc:  # noqa: BLE001
            self.log.debug("自动定位账号框失败：%s", str(exc)[:120])
        if not marked:
            return False
        return self._fill_selector(frame, '[data-cnl-user="1"]', self.settings.username, "已填写学号/账号。")

    def _fill_password(self, frame) -> bool:
        custom = (self.settings.custom_selectors or {}).get("password", "").strip()
        if custom and self._fill_selector(frame, custom, self._password()):
            self.log.info("已填写密码（自定义选择器）。")
            return True
        marked = False
        try:
            marked = bool(
                frame.evaluate(
                    """
                    () => {
                      const visible = (el) => {
                        if (!el || el.disabled || el.readOnly) return false;
                        const s = getComputedStyle(el);
                        const r = el.getBoundingClientRect();
                        return s.display !== 'none' && s.visibility !== 'hidden'
                          && r.width > 3 && r.height > 3;
                      };
                      let pwd = [...document.querySelectorAll('input[type=password]')].find(visible);
                      if (!pwd) {
                        pwd = [...document.querySelectorAll('input')].find(el => {
                          if (!visible(el)) return false;
                          const a = [el.name, el.id, el.placeholder,
                            el.getAttribute('aria-label'), el.className].join(' ').toLowerCase();
                          return /password|passwd|pwd|密码/.test(a);
                        });
                      }
                      if (!pwd) return false;
                      pwd.setAttribute('data-cnl-pass', '1');
                      return true;
                    }
                    """
                )
            )
        except Exception as exc:  # noqa: BLE001
            self.log.debug("自动定位密码框失败：%s", str(exc)[:120])
        if not marked:
            return False
        return self._fill_selector(frame, '[data-cnl-pass="1"]', self._password(), "已填写密码。")

    def _password(self) -> str:
        try:
            return self.settings.get_password()
        except Exception:
            return ""

    def _fill_selector(self, frame, selector: str, value: str, log_text: str = "") -> bool:
        if not value:
            return False
        try:
            locator = frame.locator(selector).first
            locator.wait_for(state="visible", timeout=5000)
            try:
                locator.scroll_into_view_if_needed(timeout=2000)
            except Exception:
                pass
            try:
                locator.click(timeout=1500)
            except Exception:
                locator.focus()
            locator.fill("")
            locator.type(value, delay=18)
            if log_text:
                self.log.info(log_text)
            return True
        except Exception as exc:  # noqa: BLE001
            self.log.warning("填写输入框失败（%s）：%s", selector, str(exc)[:160])
            return False

    def _select_carrier(self, frame) -> None:
        carrier = (self.settings.carrier or "").strip()
        if not carrier or carrier in {"自动识别", "自动"}:
            self.log.info("运营商：自动识别（不主动选择）")
            return
        aliases = {
            "中国移动": ["中国移动", "移动", "cmcc", "mobile", "china mobile"],
            "中国联通": ["中国联通", "联通", "unicom", "china unicom"],
            "中国电信": ["中国电信", "电信", "telecom", "chinatelecom"],
            "校园网": ["校园网", "校园", "campus", "内网", "本地"],
        }.get(carrier, [carrier])
        aliases = [a.lower() for a in aliases]
        custom = (self.settings.custom_selectors or {}).get("carrier", "").strip()
        if custom:
            try:
                locator = frame.locator(custom).first
                locator.wait_for(state="visible", timeout=3000)
                tag = locator.evaluate("el => el.tagName.toLowerCase()")
                if tag == "select":
                    try:
                        frame.select_option(custom, label=carrier)
                    except Exception:
                        frame.select_option(custom, value=carrier)
                else:
                    locator.click()
                self.log.info("已选择运营商：%s（自定义选择器）。", carrier)
                return
            except Exception as exc:  # noqa: BLE001
                self.log.warning("自定义运营商选择器失败：%s", str(exc)[:120])

        try:
            info = frame.evaluate(
                """
                (args) => {
                  const aliases = args.aliases;
                  const visible = (el) => {
                    if (!el) return false;
                    const s = getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    return s.display !== 'none' && s.visibility !== 'hidden'
                      && r.width > 3 && r.height > 3;
                  };
                  const match = (text) => {
                    const t = (text || '').toLowerCase();
                    return aliases.some(a => a && t.includes(a));
                  };
                  for (const sel of document.querySelectorAll('select')) {
                    if (!visible(sel)) continue;
                    for (const opt of sel.options) {
                      if (match(opt.textContent + ' ' + opt.value)) {
                        sel.setAttribute('data-cnl-carrier-select', '1');
                        return {type: 'select', value: opt.value, label: opt.textContent};
                      }
                    }
                  }
                  for (const el of document.querySelectorAll('input[type=radio],input[type=checkbox]')) {
                    if (!visible(el)) continue;
                    let label = '';
                    if (el.id) {
                      try {
                        const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
                        if (l) label = l.textContent || '';
                      } catch (e) {}
                    }
                    const text = [label, el.parentElement ? el.parentElement.textContent : '',
                      el.value, el.getAttribute('aria-label')].join(' ');
                    if (match(text)) {
                      el.setAttribute('data-cnl-carrier-radio', '1');
                      return {type: 'radio', label: text.trim().slice(0, 50)};
                    }
                  }
                  const nodes = [...document.querySelectorAll('div,span,li,a,button,label')]
                    .filter(visible)
                    .map(el => ({el, text: (el.textContent || '').trim()}))
                    .filter(x => x.text && x.text.length <= 18 && match(x.text))
                    .sort((a, b) => a.text.length - b.text.length);
                  if (nodes.length) {
                    nodes[0].el.setAttribute('data-cnl-carrier-click', '1');
                    return {type: 'click', label: nodes[0].text};
                  }
                  return {type: 'none'};
                }
                """,
                {"aliases": aliases},
            )
        except Exception as exc:  # noqa: BLE001
            self.log.warning("自动选择运营商失败：%s", str(exc)[:120])
            return
        if not isinstance(info, dict):
            return
        kind = info.get("type")
        try:
            if kind == "select":
                value = info.get("value")
                if value not in (None, ""):
                    frame.select_option('[data-cnl-carrier-select="1"]', value=str(value))
                else:
                    frame.select_option('[data-cnl-carrier-select="1"]', label=str(info.get("label") or carrier))
                self.log.info("已选择运营商：%s", carrier)
            elif kind == "radio":
                frame.locator('[data-cnl-carrier-radio="1"]').first.click(timeout=3000)
                self.log.info("已选择运营商：%s", carrier)
            elif kind == "click":
                frame.locator('[data-cnl-carrier-click="1"]').first.click(timeout=3000)
                frame.wait_for_timeout(500)
                option = frame.evaluate(
                    """
                    (args) => {
                      const aliases = args.aliases;
                      const visible = (el) => {
                        if (!el) return false;
                        const s = getComputedStyle(el);
                        const r = el.getBoundingClientRect();
                        return s.display !== 'none' && s.visibility !== 'hidden'
                          && r.width > 3 && r.height > 3;
                      };
                      const nodes = [...document.querySelectorAll('div,span,li,a,button,label')]
                        .filter(visible)
                        .map(el => ({el, text: (el.textContent || '').trim()}))
                        .filter(x => x.text && x.text.length <= 22 &&
                          aliases.some(a => x.text.toLowerCase().includes(a)))
                        .sort((a, b) => a.text.length - b.text.length);
                      if (!nodes.length) return false;
                      nodes[0].el.setAttribute('data-cnl-carrier-option', '1');
                      return true;
                    }
                    """,
                    {"aliases": aliases},
                )
                if option:
                    frame.locator('[data-cnl-carrier-option="1"]').first.click(timeout=3000)
                self.log.info("已选择运营商：%s", carrier)
            else:
                self.log.warning("没有自动找到运营商选项，继续使用页面默认值。")
        except Exception as exc:  # noqa: BLE001
            self.log.warning("选择运营商时出错：%s", str(exc)[:160])

    def _check_agreement(self, frame) -> None:
        try:
            clicked = frame.evaluate(
                """
                () => {
                  const visible = (el) => {
                    if (!el) return false;
                    const s = getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    return s.display !== 'none' && s.visibility !== 'hidden'
                      && r.width > 3 && r.height > 3;
                  };
                  for (const el of document.querySelectorAll('input[type=checkbox]')) {
                    if (!visible(el) || el.checked) continue;
                    let label = '';
                    if (el.id) {
                      try {
                        const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
                        if (l) label = l.textContent || '';
                      } catch (e) {}
                    }
                    const text = [label, el.parentElement ? el.parentElement.textContent : '',
                      el.getAttribute('aria-label')].join(' ');
                    if (/同意|已阅读|协议|隐私/.test(text)) {
                      el.click();
                      return true;
                    }
                  }
                  return false;
                }
                """
            )
            if clicked:
                self.log.info("已勾选同意/协议选项。")
        except Exception:
            pass

    def _submit(self, frame) -> bool:
        custom = (self.settings.custom_selectors or {}).get("submit", "").strip()
        if custom:
            try:
                frame.locator(custom).first.click(timeout=4000)
                self.log.info("已点击登录（自定义选择器）。")
                return True
            except Exception as exc:  # noqa: BLE001
                self.log.warning("自定义登录按钮失败：%s", str(exc)[:120])
        try:
            found = frame.evaluate(
                """
                () => {
                  const visible = (el) => {
                    if (!el) return false;
                    const s = getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    return s.display !== 'none' && s.visibility !== 'hidden'
                      && r.width > 3 && r.height > 3;
                  };
                  const pwd = [...document.querySelectorAll('input[type=password]')].find(visible);
                  const form = pwd ? pwd.form : null;
                  const nodes = [...document.querySelectorAll(
                    'button,input[type=submit],input[type=button],a,div,span'
                  )].filter(visible);
                  let best = null, bestScore = -999;
                  for (const el of nodes) {
                    const text = ((el.innerText || el.value || '') + '').trim();
                    if (!text || text.length > 22) continue;
                    if (/注销|退出|忘记|取消|关闭|重置/.test(text)) continue;
                    let score = 0;
                    if (form && form.contains(el)) score += 45;
                    if ((el.type || '').toLowerCase() === 'submit') score += 55;
                    if (/^(登录|登陆|认证|连接|上线|确定|提交)$/.test(text)) score += 65;
                    else if (/登录|认证|连接|上线|提交/.test(text)) score += 30;
                    if (/login|submit|auth|connect/i.test(
                      ((el.className || '') + ' ' + (el.id || ''))
                    )) score += 30;
                    if (['A','DIV','SPAN'].includes(el.tagName)) score -= 4;
                    if (score > bestScore) { bestScore = score; best = el; }
                  }
                  if (!best || bestScore < 20) return false;
                  best.setAttribute('data-cnl-submit', '1');
                  return true;
                }
                """
            )
            if found:
                frame.locator('[data-cnl-submit="1"]').first.click(timeout=4000)
                self.log.info("已点击登录按钮。")
                return True
        except Exception as exc:  # noqa: BLE001
            self.log.warning("自动查找登录按钮失败：%s", str(exc)[:140])
        try:
            pwd = frame.locator("input[type=password]").first
            pwd.press("Enter")
            self.log.info("未找到登录按钮，已按回车提交。")
            return True
        except Exception:
            return False

    @staticmethod
    def _looks_logged_in(text: str) -> bool:
        if not text:
            return False
        sample = text[:3000]
        has_success = any(word in sample for word in ("登录成功", "认证成功", "已登录", "已连接"))
        has_logout = "注销" in sample or "退出登录" in sample
        has_password = "密码" in sample and "登录" in sample
        return has_success or (has_logout and not has_password)

    @staticmethod
    def _error_message(text: str) -> str:
        sample = text or ""
        for phrase in ERROR_PHRASES:
            if phrase in sample:
                for line in sample.splitlines():
                    if phrase in line:
                        return line.strip()[:180]
                return phrase
        return ""

    @staticmethod
    def _detect_captcha(page) -> bool:
        try:
            return bool(
                page.evaluate(
                    """
                    () => {
                      const visible = (el) => {
                        if (!el) return false;
                        const s = getComputedStyle(el);
                        const r = el.getBoundingClientRect();
                        return s.display !== 'none' && s.visibility !== 'hidden'
                          && r.width > 3 && r.height > 3;
                      };
                      const text = document.body ? (document.body.innerText || '') : '';
                      const hasWord = /验证码|captcha/i.test(text);
                      const input = [...document.querySelectorAll('input')].find(el => {
                        if (!visible(el)) return false;
                        const a = [el.name, el.id, el.placeholder,
                          el.getAttribute('aria-label'), el.className].join(' ').toLowerCase();
                        return /captcha|验证码|checkcode|verifycode/.test(a);
                      });
                      const img = [...document.querySelectorAll('img')].find(el => {
                        if (!visible(el)) return false;
                        return /captcha|验证码|checkcode|verifycode/i.test(el.src || '');
                      });
                      return Boolean(input) || Boolean(hasWord && img);
                    }
                    """
                )
            )
        except Exception:
            return False

    def _manual_result(self, page, message: str, captcha: bool = False) -> BrowserOutcome:
        shot, dump = self._save_debug(page, "manual")
        return BrowserOutcome(
            False,
            message,
            needs_manual=True,
            captcha=captcha,
            page_text=_text_of(page),
            screenshot=shot,
            html_dump=dump,
        )

    def _save_debug(self, page, reason: str) -> tuple[str, str]:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        shot_path = self._last_dir / f"{reason}-{stamp}.png"
        html_path = self._last_dir / f"{reason}-{stamp}.html"
        shot = ""
        dump = ""
        try:
            page.screenshot(path=str(shot_path), full_page=True, timeout=10000)
            shot = str(shot_path)
            self.log.info("已保存页面截图：%s", shot)
        except Exception:
            pass
        try:
            html_path.write_text(page.content(), encoding="utf-8", errors="replace")
            dump = str(html_path)
        except Exception:
            pass
        return shot, dump


__all__ = ["BrowserLogin", "BrowserOutcome", "BrowserUnavailable"]
