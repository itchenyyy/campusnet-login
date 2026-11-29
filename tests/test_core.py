from __future__ import annotations

import shutil
import sys
import unittest
import uuid
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TEST_TMP = ROOT / ".tmp" / "tests"
TEST_TMP.mkdir(parents=True, exist_ok=True)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def temp_dir() -> Path:
    """Create a normal workspace directory.

    tempfile.TemporaryDirectory creates a 0700 directory that the DSH
    workspace sandbox cannot reopen; a plain mkdir keeps the parent ACL.
    """
    path = TEST_TMP / f"case-{uuid.uuid4().hex}"
    path.mkdir()
    return path


def remove_dir(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)

from campusnet.browser_login import BrowserOutcome
from campusnet.config import ConfigError, ConfigStore, Settings
from campusnet.engine import AuthEngine
from campusnet.monitor import Monitor, in_quiet, seconds_until_quiet_end
from campusnet.network import ProbeResult, looks_like_portal, normalize_url, safe_url
from campusnet.security import SecurityError, mask_secret, protect_text, unprotect_text


class SecurityTests(unittest.TestCase):
    def test_dpapi_roundtrip(self) -> None:
        token = protect_text("S3cret!中文")
        self.assertNotIn("S3cret", token)
        self.assertEqual(unprotect_text(token), "S3cret!中文")

    def test_empty_and_mask(self) -> None:
        self.assertEqual(protect_text(""), "")
        self.assertEqual(unprotect_text(""), "")
        self.assertEqual(mask_secret("123456"), "1****6")
        self.assertEqual(mask_secret("ab"), "**")

    def test_bad_token(self) -> None:
        with self.assertRaises(SecurityError):
            unprotect_text("not-base64!!!")


class ConfigTests(unittest.TestCase):
    def test_normalization(self) -> None:
        settings = Settings.from_dict(
            {
                "username": " 20230001 ",
                "carrier": "不存在",
                "quiet_start": "7:5",
                "quiet_end": "8:00",
                "check_interval": 999,
                "custom_selectors": {"username": "#u", "bad": 3},
            }
        )
        self.assertEqual(settings.username, "20230001")
        self.assertEqual(settings.carrier, "中国移动")
        self.assertEqual(settings.quiet_start, "07:05")
        self.assertEqual(settings.quiet_end, "08:00")
        self.assertEqual(settings.check_interval, 600)
        self.assertEqual(settings.custom_selectors, {"username": "#u"})

    def test_store_roundtrip_and_encrypted_password(self) -> None:
        tmp = temp_dir()
        self.addCleanup(remove_dir, tmp)
        path = tmp / "config.json"
        store = ConfigStore(path)
        settings = Settings(username="20230001", portal_url="http://10.0.0.55")
        settings.set_password("MyPassword123")
        store.save(settings)

        raw = path.read_text(encoding="utf-8")
        self.assertNotIn("MyPassword123", raw)
        loaded = ConfigStore(path).load()
        self.assertEqual(loaded.username, "20230001")
        self.assertEqual(loaded.get_password(), "MyPassword123")

    def test_bad_config_is_backed_up(self) -> None:
        tmp = temp_dir()
        self.addCleanup(remove_dir, tmp)
        path = tmp / "config.json"
        path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(ConfigError):
            ConfigStore(path).load()
        self.assertFalse(path.exists())
        backups = list(tmp.glob("config.broken-*.json"))
        self.assertEqual(len(backups), 1)

    def test_validate(self) -> None:
        with self.assertRaises(ConfigError):
            Settings().validate()
        settings = Settings(username="20230001")
        settings.set_password("pw")
        settings.validate()
        settings.check_interval = 5
        with self.assertRaises(ConfigError):
            settings.validate()


class MonitorTests(unittest.TestCase):
    def test_manual_hold_is_explicit(self) -> None:
        monitor = Monitor(None, None, lambda _status: None)  # type: ignore[arg-type]
        monitor.set_armed(True)
        self.assertFalse(monitor.is_manual_hold())
        monitor.hold_for_manual()
        self.assertTrue(monitor.is_manual_hold())
        monitor.set_armed(True)
        self.assertTrue(monitor.is_manual_hold(), "保存设置不应解除人工验证等待")
        monitor.clear_manual_hold()
        self.assertFalse(monitor.is_manual_hold())


class QuietTests(unittest.TestCase):
    def settings(self, **kwargs) -> Settings:
        values = {"quiet_enabled": True, "quiet_start": "23:00", "quiet_end": "08:00"}
        values.update(kwargs)
        return Settings(**values)

    def test_overnight(self) -> None:
        settings = self.settings()
        self.assertTrue(in_quiet(datetime(2026, 1, 1, 23, 0), settings))
        self.assertTrue(in_quiet(datetime(2026, 1, 2, 0, 30), settings))
        self.assertTrue(in_quiet(datetime(2026, 1, 2, 7, 59), settings))
        self.assertFalse(in_quiet(datetime(2026, 1, 2, 8, 0), settings))
        self.assertFalse(in_quiet(datetime(2026, 1, 1, 22, 59), settings))

    def test_daytime_and_disabled(self) -> None:
        settings = self.settings(quiet_start="12:00", quiet_end="13:00")
        self.assertTrue(in_quiet(datetime(2026, 1, 1, 12, 30), settings))
        self.assertFalse(in_quiet(datetime(2026, 1, 1, 13, 0), settings))
        settings.quiet_enabled = False
        self.assertFalse(in_quiet(datetime(2026, 1, 1, 23, 30), settings))

    def test_seconds_until_end(self) -> None:
        settings = self.settings()
        self.assertAlmostEqual(
            seconds_until_quiet_end(datetime(2026, 1, 1, 23, 30), settings),
            8.5 * 3600,
            places=0,
        )
        self.assertAlmostEqual(
            seconds_until_quiet_end(datetime(2026, 1, 2, 7, 30), settings),
            0.5 * 3600,
            places=0,
        )
        self.assertEqual(seconds_until_quiet_end(datetime(2026, 1, 2, 8, 0), settings), 0.0)


class NetworkTests(unittest.TestCase):
    def test_url_helpers(self) -> None:
        self.assertEqual(normalize_url("10.0.0.55/a79.htm"), "http://10.0.0.55/a79.htm")
        self.assertEqual(normalize_url("  https://a.example/login  "), "https://a.example/login")
        self.assertEqual(safe_url("http://a.example/login?token=secret#x"), "http://a.example/login")

    def test_portal_detection(self) -> None:
        self.assertTrue(looks_like_portal("<form><input type=password></form>"))
        self.assertTrue(looks_like_portal("校园网 登录 认证"))
        self.assertFalse(looks_like_portal("hello world"))


class FakeBrowser:
    def __init__(self, outcome: BrowserOutcome) -> None:
        self.outcome = outcome
        self.calls: list[str] = []

    def run(self, url: str) -> BrowserOutcome:
        self.calls.append(url)
        return self.outcome


class EngineTests(unittest.TestCase):
    def make_engine(self, probes, outcome=None, factory=None):
        tmp = temp_dir()
        self.addCleanup(remove_dir, tmp)
        store = ConfigStore(tmp / "config.json")
        settings = Settings(username="20230001")
        settings.set_password("pw")
        store.save(settings)
        if outcome is None:
            outcome = BrowserOutcome(True, "认证成功", submitted=True)
        fake = FakeBrowser(outcome)
        engine = AuthEngine(
            store,
            online_check=lambda: next(probes),
            browser_factory=factory or (lambda _settings, _logger: fake),
        )
        return engine, store, settings, fake

    def test_already_online_short_circuits(self) -> None:
        engine, _store, settings, fake = self.make_engine(iter([ProbeResult(True)]))
        result = engine.login(settings)
        self.assertTrue(result.success)
        self.assertEqual(fake.calls, [])

    def test_submit_then_online(self) -> None:
        probes = iter([ProbeResult(False), ProbeResult(True)])
        engine, store, settings, fake = self.make_engine(probes)
        with patch("campusnet.engine.time.sleep", return_value=None):
            result = engine.login(settings, "http://portal.test/login")
        self.assertTrue(result.success)
        self.assertEqual(fake.calls, ["http://portal.test/login"])
        self.assertEqual(store.load().portal_url, "http://portal.test/login")
        self.assertTrue(store.load().last_success)

    def test_no_portal_found(self) -> None:
        engine, _store, settings, fake = self.make_engine(iter([ProbeResult(False)]))
        with patch("campusnet.engine.detect_portal", return_value=ProbeResult(False)):
            result = engine.login(settings)
        self.assertFalse(result.success)
        self.assertIn("没有找到认证页", result.message)
        self.assertEqual(fake.calls, [])

    def test_manual_needed(self) -> None:
        outcome = BrowserOutcome(False, "需要验证码", needs_manual=True, captcha=True)
        engine, _store, settings, _fake = self.make_engine(
            iter([ProbeResult(False)]), outcome=outcome
        )
        result = engine.login(settings, "http://portal.test/login")
        self.assertFalse(result.success)
        self.assertEqual(result.detail, "需要人工完成验证码或页面操作")


if __name__ == "__main__":
    unittest.main(verbosity=2)
