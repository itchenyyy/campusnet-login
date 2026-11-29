from __future__ import annotations

import ctypes
import sys
import time
import tkinter as tk
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import ImageGrab  # noqa: E402

from app import CampusNetApp  # noqa: E402


def capture(root: tk.Tk, name: str) -> None:
    root.lift()
    root.attributes("-topmost", True)
    root.update_idletasks()
    root.update()
    time.sleep(0.3)
    root.update()
    rect = wintypes.RECT()
    hwnd = root.winfo_id()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    x, y = rect.left, rect.top
    w, h = rect.right - rect.left, rect.bottom - rect.top
    image = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
    out = ROOT / ".tmp" / f"{name}.png"
    out.parent.mkdir(exist_ok=True)
    image.save(out)
    root.attributes("-topmost", False)
    print(f"{name}: {w}x{h} -> {out}")


def main() -> int:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    root = tk.Tk()
    app = CampusNetApp(root, background=False)
    app._start_monitor = lambda: None  # 不触发真实联网
    root.update_idletasks()
    root.update()
    time.sleep(0.4)
    root.update()
    app.footer_path.configure(text="配置与日志：应用数据目录")
    print("window:", root.winfo_geometry())
    print("username entry:", app.entry_username.get())
    print("carrier:", app.combo_carrier.get())
    print("interval:", app.var_interval.get())
    capture(root, "ui-auth")
    app.notebook.select(1)
    capture(root, "ui-auto")
    app.notebook.select(2)
    capture(root, "ui-advanced")
    body = app.log_text.get("1.0", "end").strip()
    print("log lines:", len(body.splitlines()))
    root.destroy()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
