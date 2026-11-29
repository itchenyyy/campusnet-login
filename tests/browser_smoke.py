"""用真实 Edge 跑一遍本地模拟认证页；需要 Playwright 与可用的 Edge。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from campusnet.browser_login import BrowserLogin
from campusnet.config import Settings
from mock_portal import start_server


def main() -> int:
    server, _thread, url = start_server()
    settings = Settings(username="20230001", carrier="中国移动", show_browser=False)
    settings.set_password("test1234")
    try:
        outcome = BrowserLogin(settings, headless=True).run(url)
        print(f"ok={outcome.ok} submitted={outcome.submitted} manual={outcome.needs_manual}")
        print(f"message={outcome.message}")
        print(f"page_text={outcome.page_text[:300]!r}")
        if outcome.screenshot:
            print(f"screenshot={outcome.screenshot}")
        return 0 if outcome.ok and outcome.submitted else 1
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
