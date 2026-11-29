from __future__ import annotations

import argparse
import ctypes
import logging
import math
import os
import queue
import sys
import tempfile
import threading
import tkinter as tk
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox, ttk

from campusnet import APP_TITLE, __version__, autostart, paths
from campusnet.config import ConfigError, ConfigStore, Settings, clock_text
from campusnet.engine import AuthEngine, AuthResult
from campusnet.monitor import Monitor, RuntimeStatus
from campusnet.network import ProbeResult, detect_portal, normalize_url, safe_url
from campusnet.single_instance import SingleInstance

BG = "#F2F2F7"
CARD = "#FFFFFF"
CARD2 = "#E9E9EE"
BORDER = "#E5E5EA"
TEXT = "#1C1C1E"
MUTED = "#8E8E93"
ACCENT = "#007AFF"
ACCENT_HOVER = "#0066D6"
GREEN = "#34C759"
RED = "#FF3B30"
AMBER = "#FF9500"
PURPLE = "#AF52DE"
CYAN = "#32ADE6"
FONT = "Microsoft YaHei UI"


def round_rect(canvas: tk.Canvas, x1, y1, x2, y2, radius, **kwargs):
    """在 Canvas 上用真实圆弧画圆角矩形，返回 item id。"""
    radius = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    points: list[tuple[float, float]] = []
    corners = (
        (x1 + radius, y1 + radius, 180.0, 270.0),  # 左上
        (x2 - radius, y1 + radius, 270.0, 360.0),  # 右上
        (x2 - radius, y2 - radius, 0.0, 90.0),     # 右下
        (x1 + radius, y2 - radius, 90.0, 180.0),   # 左下
    )
    for cx, cy, start, end in corners:
        for i in range(17):
            angle = math.radians(start + (end - start) * i / 16)
            points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    return canvas.create_polygon(points, smooth=False, **kwargs)


class DarkCheck(tk.Frame):
    """iOS 风格开关；名字保留是为了不改变现有调用方。"""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        variable: tk.BooleanVar,
        command=None,
        bg: str = CARD,
    ) -> None:
        super().__init__(parent, bg=bg, cursor="hand2")
        self.variable = variable
        self.command = command
        self.canvas = tk.Canvas(
            self, width=40, height=24, bg=bg, highlightthickness=0, cursor="hand2"
        )
        self.canvas.pack(side=tk.LEFT, padx=(0, 10))
        self.track = round_rect(
            self.canvas, 1, 3, 39, 21, 9,
            fill=CARD2, outline="", width=0,
        )
        self.knob = self.canvas.create_oval(
            4, 5, 20, 21, fill="#FFFFFF", outline="#D1D1D6", width=1
        )
        self.label = tk.Label(
            self,
            text=text,
            bg=bg,
            fg=TEXT,
            font=(FONT, 10),
            anchor="w",
            cursor="hand2",
        )
        self.label.pack(side=tk.LEFT)
        for widget in (self, self.canvas, self.label):
            widget.bind("<Button-1>", self._toggle)
        self.variable.trace_add("write", self._sync)
        self._sync()

    def _toggle(self, _event=None) -> None:
        self.variable.set(not self.variable.get())
        if self.command is not None:
            self.command()

    def _sync(self, *_args) -> None:
        selected = bool(self.variable.get())
        self.canvas.itemconfigure(self.track, fill=ACCENT if selected else CARD2)
        if selected:
            self.canvas.coords(self.knob, 20, 4, 36, 20)
            self.canvas.itemconfigure(self.knob, outline=ACCENT)
        else:
            self.canvas.coords(self.knob, 4, 4, 20, 20)
            self.canvas.itemconfigure(self.knob, outline="#D1D1D6")


class SegmentedControl(tk.Canvas):
    """iOS 分段控件：浅灰轨道 + 白色选中胶囊。"""

    def __init__(self, parent, items, command, width=336, height=38, bg=BG):
        super().__init__(
            parent, width=width, height=height, bg=bg,
            highlightthickness=0, bd=0, cursor="hand2",
        )
        self.items = list(items)
        self.command = command
        self.index = 0
        self.bind("<Button-1>", self._on_click)
        self.bind("<Configure>", lambda _e: self._draw())
        self._draw()

    def _on_click(self, event) -> None:
        width = max(1, self.winfo_width())
        index = int(event.x / (width / len(self.items)))
        index = max(0, min(len(self.items) - 1, index))
        if index != self.index:
            self.index = index
            self._draw()
        self.command(index)

    def select(self, index: int) -> None:
        if 0 <= index < len(self.items) and index != self.index:
            self.index = index
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())
        round_rect(
            self, 0.5, 0.5, width - 0.5, height - 0.5,
            height / 2, fill=CARD2, outline="", width=0,
        )
        seg = width / len(self.items)
        x1 = self.index * seg + 3
        x2 = (self.index + 1) * seg - 3
        round_rect(
            self, x1, 3, x2, height - 3,
            (height - 6) / 2, fill="#FFFFFF", outline="", width=0,
        )
        for i, text in enumerate(self.items):
            cx = seg * i + seg / 2
            self.create_text(
                cx, height / 2,
                text=text,
                fill=ACCENT if i == self.index else "#636366",
                font=(FONT, 10, "bold" if i == self.index else "normal"),
            )


class StatusPill(tk.Canvas):
    """顶部状态胶囊，颜色随运行状态变化。"""

    def __init__(self, parent, bg=BG):
        super().__init__(
            parent, width=112, height=30, bg=bg,
            highlightthickness=0, bd=0,
        )
        self.text = "正在启动"
        self.color = MUTED
        self.tint = "#EFEFF4"
        self._draw()

    def set(self, text: str, color: str, tint: str) -> None:
        self.text = text
        self.color = color
        self.tint = tint
        self.configure(width=max(108, 28 + len(text) * 15))
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        width = max(108, 28 + len(self.text) * 15)
        height = 30
        round_rect(
            self, 0.5, 0.5, width - 0.5, height - 0.5,
            height / 2, fill=self.tint, outline="", width=0,
        )
        self.create_oval(14, 12, 20, 18, fill=self.color, outline="")
        self.create_text(
            28, height / 2, anchor="w", text=self.text,
            fill=self.color, font=(FONT, 8, "bold"),
        )


class PageStack(tk.Frame):
    """轻量页面容器，替代 ttk.Notebook，避免主题自带的 3D 外框。"""

    def __init__(self, parent):
        super().__init__(parent, bg=BG, highlightthickness=0, bd=0)
        self.pages: list[tk.Frame] = []
        self._current = -1

    def add(self, page: tk.Frame, text: str = "") -> None:
        page.place(x=0, y=0, relwidth=1, relheight=1)
        self.pages.append(page)
        if self._current < 0:
            self.select(0)
        else:
            self.pages[self._current].lift()

    def index(self, which="current") -> int:
        return self._current

    def select(self, index: int) -> None:
        page = self.pages[index]
        page.lift()
        self._current = index
        self.event_generate("<<NotebookTabChanged>>", when="tail")


class RoundButton(tk.Canvas):
    """Canvas 自绘圆角按钮，替代 Windows 方形原生按钮。"""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command,
        *,
        bg: str,
        fg: str,
        hover: str,
        font,
        width: int | None = None,
        height: int = 36,
        radius: int = 10,
        parent_bg: str = CARD,
    ) -> None:
        self._text = text
        self._command = command
        self._bg = bg
        self._fg = fg
        self._hover = hover
        self._font = font
        self._radius = radius
        self._state = tk.NORMAL
        self._hovering = False
        try:
            text_width = tkfont.Font(font=font).measure(text)
        except Exception:
            text_width = len(text) * 12
        request_width = max(72, text_width + 34)
        if width:
            request_width = max(request_width, int(width) * 9 + 18)
        super().__init__(
            parent,
            width=request_width,
            height=height,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._click)
        self.bind("<Return>", lambda _e: self.invoke())
        self.bind("<space>", lambda _e: self.invoke())
        self.bind("<Configure>", lambda _e: self._draw())
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        height = self.winfo_height()
        if width <= 1:
            width = max(1, self.winfo_reqwidth())
        if height <= 1:
            height = max(1, self.winfo_reqheight())
        if self._state == tk.DISABLED:
            fill, fg = CARD2, "#C7C7CC"
        else:
            fill = self._hover if self._hovering else self._bg
            fg = self._fg
        round_rect(
            self, 1, 1, width - 1, height - 1, self._radius,
            fill=fill, outline="", width=0,
        )
        self.create_text(
            width / 2, height / 2, text=self._text,
            fill=fg, font=self._font,
        )

    def _enter(self, _event=None) -> None:
        if self._state != tk.DISABLED:
            self._hovering = True
            self._draw()

    def _leave(self, _event=None) -> None:
        self._hovering = False
        self._draw()

    def _click(self, _event=None) -> None:
        self.invoke()

    def invoke(self) -> None:
        if self._state != tk.DISABLED and self._command is not None:
            self._command()

    def configure(self, cnf=None, **kw):
        custom = {}
        for key in ("text", "bg", "fg", "hover", "state", "font"):
            if key in kw:
                custom[key] = kw.pop(key)
        if cnf:
            for key in ("text", "bg", "fg", "hover", "state", "font"):
                if key in cnf:
                    custom[key] = cnf.pop(key)
        if "text" in custom:
            self._text = str(custom["text"])
            try:
                measured = tkfont.Font(font=self._font).measure(self._text)
                super().configure(width=max(72, measured + 34))
            except Exception:
                pass
        if "bg" in custom:
            self._bg = str(custom["bg"])
        if "fg" in custom:
            self._fg = str(custom["fg"])
        if "hover" in custom:
            self._hover = str(custom["hover"])
        if "font" in custom:
            self._font = custom["font"]
        if "state" in custom:
            self._state = custom["state"]
        if custom:
            self._draw()
            return None
        return super().configure(cnf, **kw)

    config = configure


class QueueLogHandler(logging.Handler):
    def __init__(self, events: queue.Queue) -> None:
        super().__init__()
        self.events = events

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.events.put(("log", record.levelno, self.format(record)))
        except Exception:
            pass


def setup_logging(events: queue.Queue) -> logging.Logger:
    logger = logging.getLogger("campusnet")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass
    def make_file_handler(log_path: Path) -> RotatingFileHandler:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        return RotatingFileHandler(
            log_path,
            maxBytes=1_500_000,
            backupCount=3,
            encoding="utf-8",
        )

    try:
        file_handler = make_file_handler(paths.log_file_path())
    except OSError:
        # 某些受限账户不允许写 APPDATA；退回临时目录，保证 UI 仍能启动。
        fallback = Path(tempfile.gettempdir()) / "CampusNetLogin" / "logs" / "app.log"
        file_handler = make_file_handler(fallback)
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s  %(levelname)-7s  %(message)s", "%Y-%m-%d %H:%M:%S")
    )
    logger.addHandler(file_handler)
    queue_handler = QueueLogHandler(events)
    queue_handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
    logger.addHandler(queue_handler)
    return logger


class CampusNetApp:
    def __init__(self, root: tk.Tk, background: bool = False) -> None:
        self.root = root
        self.background = background
        try:
            self.ui_scale = max(1.0, min(2.0, root.winfo_fpixels("1i") / 96.0))
        except Exception:
            self.ui_scale = 1.0
        self.events: queue.Queue = queue.Queue()
        self.store = ConfigStore()
        self.monitor: Monitor | None = None
        self.engine: AuthEngine | None = None
        self.busy = False
        self._closing = False
        self._log = logging.getLogger("campusnet.ui")
        self._load_error = ""
        try:
            self.settings = self.store.load()
        except ConfigError as exc:
            self._load_error = str(exc)
            self.settings = Settings()

        self._build_style()
        self._build_ui()
        self._load_form()
        self._setup_logging()
        self._bind_shortcuts()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.report_callback_exception = self._report_callback_exception
        self._center_window()
        self._set_status("paused", "正在启动", "准备后台监控…")

        if background and self.settings.username and self.settings.password_token:
            self.root.withdraw()
        else:
            self.root.deiconify()
        self.root.after(200, self._start_monitor)
        self.root.after(250, self._drain_events)
        self.root.after(800, self._poll_show_request)
        if self._load_error:
            self.root.after(600, lambda: self._warn("配置读取失败", self._load_error))

    # ------------------------------------------------------------------ 样式
    def _build_style(self) -> None:
        self.root.configure(bg=BG)
        self.root.title(f"{APP_TITLE}  v{__version__}")
        min_height = round(620 + 60 * max(0.0, self.ui_scale - 1.0) / 0.25)
        self.root.minsize(round(880 * self.ui_scale), min_height)
        try:
            icon = paths.icon_path()
            if icon.exists() and sys.platform == "win32":
                self.root.iconbitmap(default=str(icon))
        except Exception:
            pass
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            "Dark.TEntry",
            fieldbackground=BG,
            foreground=TEXT,
            insertcolor=TEXT,
            bordercolor=BG,
            lightcolor=BG,
            darkcolor=BG,
            padding=9,
            font=(FONT, 10),
        )
        style.map(
            "Dark.TEntry",
            bordercolor=[("focus", ACCENT)],
            lightcolor=[("focus", ACCENT)],
            darkcolor=[("focus", ACCENT)],
        )
        style.configure(
            "Dark.TCombobox",
            fieldbackground=BG,
            background=CARD,
            foreground=TEXT,
            arrowcolor=MUTED,
            bordercolor=BG,
            lightcolor=BG,
            darkcolor=BG,
            padding=8,
            font=(FONT, 10),
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", BG)],
            foreground=[("readonly", TEXT)],
            selectbackground=[("readonly", BG)],
            selectforeground=[("readonly", TEXT)],
            bordercolor=[("focus", ACCENT)],
        )
        style.configure(
            "Dark.TCheckbutton",
            background=CARD,
            foreground=TEXT,
            font=(FONT, 10),
            focuscolor=CARD,
        )
        style.configure(
            "Dark.Vertical.TScrollbar",
            width=8,
            background="#C7C7CC",
            troughcolor=BG,
            bordercolor=BG,
            arrowcolor=MUTED,
            lightcolor="#C7C7CC",
            darkcolor="#C7C7CC",
            gripcount=0,
        )
        style.map("Dark.Vertical.TScrollbar", background=[("active", "#AEAEB2")])

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill=tk.X, padx=24, pady=(14, 6))

        left = tk.Frame(header, bg=BG)
        left.pack(side=tk.LEFT)
        try:
            icon_path = paths.resource_path("icon-42.png")
            if not icon_path.exists():
                icon_path = paths.resource_path("icon.png")
            icon = tk.PhotoImage(file=str(icon_path))
            if icon.width() != 42:
                icon = icon.subsample(24, 24)
            self._header_icon = icon
            tk.Label(left, image=self._header_icon, bg=BG).pack(
                side=tk.LEFT, padx=(0, 12)
            )
        except Exception:
            self._header_icon = None

        brand = tk.Frame(left, bg=BG)
        brand.pack(side=tk.LEFT)
        tk.Label(
            brand,
            text="校园网一键认证",
            bg=BG,
            fg=TEXT,
            font=(FONT, 21, "bold"),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            brand,
            text="打开认证页 · 自动填写 · 断线重连",
            bg=BG,
            fg=MUTED,
            font=(FONT, 9),
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))

        self.header_pill = StatusPill(header, bg=BG)
        self.header_pill.pack(side=tk.RIGHT, pady=(6, 0))

        footer = tk.Frame(self.root, bg=BG)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=24, pady=(0, 12))
        self.footer_path = tk.Label(
            footer,
            text=f"配置与日志：{paths.data_dir()}",
            bg=BG,
            fg="#AEAEB2",
            font=(FONT, 8),
            anchor="w",
        )
        self.footer_path.pack(side=tk.LEFT)
        self.exit_button = tk.Button(
            footer,
            text="退出程序",
            command=self._quit,
            bg=BG,
            fg=MUTED,
            activebackground=BG,
            activeforeground=RED,
            relief=tk.FLAT,
            bd=0,
            cursor="hand2",
            font=(FONT, 9),
            padx=8,
            pady=3,
        )
        self.exit_button.pack(side=tk.RIGHT)

        self.tabbar = SegmentedControl(
            self.root, ["认证", "自动化", "高级"], self._select_tab, height=34
        )
        self.tabbar.pack(anchor="w", padx=24, pady=(6, 8))

        # Notebook 放在单独的宿主里，保持页面布局稳定。
        self.page_host = tk.Frame(self.root, bg=BG)
        self.page_host.pack(fill=tk.BOTH, expand=True, padx=24, pady=(0, 6))
        self.notebook = PageStack(self.page_host)
        self.notebook.place(x=0, y=0, relwidth=1, relheight=1)
        self.notebook.bind(
            "<<NotebookTabChanged>>",
            lambda _e: self.tabbar.select(self.notebook.index("current")),
        )
        self._build_auth_tab()
        self._build_auto_tab()
        self._build_advanced_tab()

    def _select_tab(self, index: int) -> None:
        self.notebook.select(index)
        self.tabbar.select(index)

    def _card(self, parent: tk.Widget) -> tk.Frame:
        """白色圆角卡片：背景由 Canvas 绘制，子控件仍按普通 Frame 布局。"""
        card = tk.Frame(parent, bg=BG, highlightthickness=0, bd=0)
        background = tk.Canvas(card, bg=BG, highlightthickness=0, bd=0)
        background.place(x=0, y=0, relwidth=1, relheight=1)

        def draw(_event=None) -> None:
            width = card.winfo_width()
            height = card.winfo_height()
            background.delete("all")
            if width < 4 or height < 4:
                return
            round_rect(
                background,
                0.5, 0.5, width - 0.5, height - 0.5, 14,
                fill=CARD, outline=BORDER, width=1,
            )

        card.bind("<Configure>", draw, add="+")
        card.after_idle(draw)
        card._background = background  # type: ignore[attr-defined]
        return card

    def _button(
        self,
        parent: tk.Widget,
        text: str,
        command,
        primary: bool = False,
        danger: bool = False,
        width: int | None = None,
    ) -> RoundButton:
        if primary:
            bg, fg, hover = ACCENT, "#FFFFFF", ACCENT_HOVER
        elif danger:
            bg, fg, hover = "#FFEBE9", RED, "#FFD7D3"
        else:
            bg, fg, hover = BG, ACCENT, "#E5F1FF"
        try:
            parent_bg = parent.cget("bg")
        except Exception:
            parent_bg = CARD
        return RoundButton(
            parent,
            text,
            command,
            bg=bg,
            fg=fg,
            hover=hover,
            font=(FONT, 10, "bold" if primary else "normal"),
            width=width,
            height=36 if primary else 34,
            parent_bg=parent_bg,
        )

    def _label(self, parent: tk.Widget, text: str, muted: bool = False, size: int = 9) -> tk.Label:
        return tk.Label(
            parent,
            text=text,
            bg=CARD,
            fg=MUTED if muted else TEXT,
            font=(FONT, size, "bold" if size >= 12 else "normal"),
            anchor="w",
            justify=tk.LEFT,
        )

    def _build_auth_tab(self) -> None:
        tab = tk.Frame(self.notebook, bg=BG)
        self.notebook.add(tab, text="  认 证  ")
        tab.grid_columnconfigure(0, weight=3)
        tab.grid_columnconfigure(1, weight=2)
        tab.grid_rowconfigure(0, weight=1)

        left = self._card(tab)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12), pady=10)
        left.grid_columnconfigure(0, weight=1)

        title = tk.Frame(left, bg=CARD)
        title.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 0))
        self._label(title, "账号信息", size=12).pack(side=tk.LEFT)
        self._label(title, "密码用 Windows DPAPI 加密保存", muted=True, size=8).pack(
            side=tk.RIGHT, pady=(4, 0)
        )

        form = tk.Frame(left, bg=CARD)
        form.grid(row=1, column=0, sticky="ew", padx=20, pady=(10, 0))
        form.grid_columnconfigure(1, weight=1)

        self._label(form, "学号 / 账号").grid(row=0, column=0, sticky="w", pady=(0, 6))
        self.entry_username = ttk.Entry(form, style="Dark.TEntry")
        self.entry_username.grid(row=0, column=1, sticky="ew", padx=(12, 0), pady=(0, 6))

        self._label(form, "密码").grid(row=1, column=0, sticky="w", pady=6)
        password_row = tk.Frame(form, bg=CARD)
        password_row.grid(row=1, column=1, sticky="ew", padx=(12, 0), pady=6)
        password_row.grid_columnconfigure(0, weight=1)
        self.entry_password = ttk.Entry(password_row, style="Dark.TEntry", show="●")
        self.entry_password.grid(row=0, column=0, sticky="ew")
        self.var_show_password = tk.BooleanVar(value=False)
        DarkCheck(
            password_row,
            "显示",
            self.var_show_password,
            command=self._toggle_password,
            bg=CARD,
        ).grid(row=0, column=1, padx=(8, 0))
        self.password_hint = self._label(form, "", muted=True, size=8)
        self.password_hint.grid(row=2, column=1, sticky="w", padx=(12, 0))

        self._label(form, "运营商").grid(row=3, column=0, sticky="w", pady=6)
        self.combo_carrier = ttk.Combobox(
            form,
            style="Dark.TCombobox",
            state="readonly",
            values=["中国移动", "中国联通", "中国电信", "校园网", "自动识别"],
        )
        self.combo_carrier.grid(row=3, column=1, sticky="ew", padx=(12, 0), pady=6)

        self._label(form, "认证页地址").grid(row=4, column=0, sticky="w", pady=6)
        self.entry_portal = ttk.Entry(form, style="Dark.TEntry")
        self.entry_portal.grid(row=4, column=1, sticky="ew", padx=(12, 0), pady=6)

        portal_actions = tk.Frame(form, bg=CARD)
        portal_actions.grid(row=5, column=1, sticky="w", padx=(12, 0), pady=(2, 0))
        self.button_detect = self._button(
            portal_actions, "自动检测认证页", self._do_detect, width=14
        )
        self.button_detect.pack(side=tk.LEFT)
        self._button(portal_actions, "打开认证页", self._open_portal).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        action_row = tk.Frame(left, bg=CARD)
        action_row.grid(row=2, column=0, sticky="ew", padx=20, pady=(14, 4))
        self.button_login = self._button(
            action_row, "立即登录", self._do_login, primary=True, width=12
        )
        self.button_login.pack(side=tk.LEFT)
        self.button_save = self._button(action_row, "保存设置", self._save_settings)
        self.button_save.pack(side=tk.LEFT, padx=(10, 0))

        self.auth_hint = self._label(
            left,
            "提示：首次使用请先点“自动检测认证页”。如果学校有验证码或二次验证，"
            "自动登录会暂停并提示你手动完成一次。",
            muted=True,
            size=8,
        )
        self.auth_hint.grid(row=3, column=0, sticky="ew", padx=20, pady=(2, 10))
        self.auth_hint.configure(wraplength=520)

        right = self._card(tab)
        right.grid(row=0, column=1, sticky="nsew", pady=10)
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(6, weight=1)

        self._label(right, "运行状态", size=12).grid(
            row=0, column=0, sticky="w", padx=20, pady=(18, 6)
        )
        state_row = tk.Frame(right, bg=CARD)
        state_row.grid(row=1, column=0, sticky="w", padx=20)
        self.state_dot = tk.Canvas(
            state_row, width=12, height=12, bg=CARD, highlightthickness=0
        )
        self.state_dot.pack(side=tk.LEFT)
        self.state_dot_id = self.state_dot.create_oval(1, 1, 11, 11, fill=MUTED, outline="")
        self.state_label = tk.Label(
            state_row,
            text="正在启动",
            bg=CARD,
            fg=TEXT,
            font=(FONT, 13, "bold"),
            anchor="w",
        )
        self.state_label.pack(side=tk.LEFT, padx=(8, 0))

        self.detail_label = tk.Label(
            right,
            text="准备后台监控…",
            bg=CARD,
            fg=MUTED,
            font=(FONT, 9),
            anchor="w",
            justify=tk.LEFT,
            wraplength=310,
        )
        self.detail_label.grid(row=2, column=0, sticky="ew", padx=20, pady=(7, 0))

        self.last_label = tk.Label(
            right,
            text="上次成功：—",
            bg=CARD,
            fg="#AEAEB2",
            font=(FONT, 8),
            anchor="w",
        )
        self.last_label.grid(row=3, column=0, sticky="ew", padx=20, pady=(8, 0))

        tk.Frame(right, bg=BORDER, height=1).grid(
            row=4, column=0, sticky="ew", padx=20, pady=(14, 10)
        )

        log_head = tk.Frame(right, bg=CARD)
        log_head.grid(row=5, column=0, sticky="new", padx=20)
        self._label(log_head, "最近日志", size=10).pack(side=tk.LEFT)
        self._button(log_head, "打开日志", self._open_logs).pack(side=tk.RIGHT)

        log_wrap = tk.Frame(right, bg=CARD)
        log_wrap.grid(row=6, column=0, sticky="nsew", padx=20, pady=(8, 14))
        log_wrap.grid_columnconfigure(0, weight=1)
        log_wrap.grid_rowconfigure(0, weight=1)
        self.log_text = tk.Text(
            log_wrap,
            height=12,
            width=1,
            bg="#F2F2F7",
            fg="#3A3A3C",
            insertbackground=TEXT,
            selectbackground="#D6E4FF",
            relief=tk.FLAT,
            bd=0,
            wrap=tk.CHAR,
            font=(FONT, 8),
            padx=10,
            pady=10,
            state=tk.DISABLED,
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(
            log_wrap,
            orient=tk.VERTICAL,
            command=self.log_text.yview,
            style="Dark.Vertical.TScrollbar",
        )
        scroll.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.tag_configure("info", foreground="#3A3A3C")
        self.log_text.tag_configure("warning", foreground="#C93400")
        self.log_text.tag_configure("error", foreground=RED)
        self.log_text.tag_configure("success", foreground="#248A3D")

    def _build_auto_tab(self) -> None:
        tab = tk.Frame(self.notebook, bg=BG)
        self.notebook.add(tab, text="  自 动 化  ")
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(0, weight=1)

        card = self._card(tab)
        card.grid(row=0, column=0, sticky="nsew", pady=10)
        card.grid_columnconfigure(0, weight=1, uniform="auto")
        card.grid_columnconfigure(1, weight=1, uniform="auto")
        card.grid_rowconfigure(0, weight=1)

        left = tk.Frame(card, bg=CARD)
        left.grid(row=0, column=0, sticky="nsew", padx=(22, 14), pady=(12, 8))
        left.grid_columnconfigure(0, weight=1)

        right = tk.Frame(card, bg=CARD)
        right.grid(row=0, column=1, sticky="nsew", padx=(14, 22), pady=(12, 8))
        right.grid_columnconfigure(0, weight=1)

        self.var_auto_start = tk.BooleanVar(value=False)
        self.var_startup_login = tk.BooleanVar(value=True)
        self.var_auto_reconnect = tk.BooleanVar(value=True)
        self.var_show_browser = tk.BooleanVar(value=False)
        self.var_minimize = tk.BooleanVar(value=True)
        self.var_quiet_enabled = tk.BooleanVar(value=True)
        self.var_quiet_start = tk.StringVar(value="23:00")
        self.var_quiet_end = tk.StringVar(value="08:00")
        self.var_interval = tk.StringVar(value="30")

        self._label(left, "启动与重连", size=12).grid(
            row=0, column=0, sticky="w", pady=(0, 4)
        )
        self._check(
            left,
            "开机自动启动（登录 Windows 后自动运行）",
            self.var_auto_start,
            row=1,
            desc="在“启动”文件夹创建快捷方式，不需要管理员权限。",
            padx=0,
        )
        self._check(
            left,
            "启动后自动认证",
            self.var_startup_login,
            row=3,
            desc="关闭后，程序启动时只监控，等你点一次“立即登录”后才自动重连。",
            padx=0,
        )
        self._check(
            left,
            "断线后自动重连",
            self.var_auto_reconnect,
            row=5,
            desc="检测到未联网时自动打开认证页并提交。",
            padx=0,
        )
        self._check(
            left,
            "认证时显示浏览器窗口",
            self.var_show_browser,
            row=7,
            desc="调试时打开；平时保持关闭，后台运行更快。",
            padx=0,
        )
        self._check(
            left,
            "关闭窗口时最小化到任务栏",
            self.var_minimize,
            row=9,
            desc="不退出监控。要完全退出请点底部“退出程序”。",
            padx=0,
        )

        tk.Frame(left, bg=BORDER, height=1).grid(
            row=11, column=0, sticky="ew", pady=(9, 6)
        )
        left_note = self._label(
            left,
            "开机自启只对当前 Windows 用户生效；程序完全退出后不会在后台运行。",
            muted=True,
            size=8,
        )
        left_note.configure(wraplength=360)
        left_note.grid(row=12, column=0, sticky="w")

        self._label(right, "夜间免打扰", size=12).grid(
            row=0, column=0, sticky="w", pady=(0, 4)
        )
        self._check(
            right,
            "启用免打扰时段",
            self.var_quiet_enabled,
            row=1,
            desc="学校 23:00 断网、08:00 恢复；时段内不尝试认证。",
            command=self._update_quiet_state,
            padx=0,
        )

        quiet_row = tk.Frame(right, bg=CARD)
        quiet_row.grid(row=3, column=0, sticky="w", pady=(4, 0))
        self._label(quiet_row, "从").pack(side=tk.LEFT)
        self.entry_quiet_start = ttk.Entry(
            quiet_row, textvariable=self.var_quiet_start, style="Dark.TEntry", width=7
        )
        self.entry_quiet_start.pack(side=tk.LEFT, padx=6)
        self._label(quiet_row, "到").pack(side=tk.LEFT)
        self.entry_quiet_end = ttk.Entry(
            quiet_row, textvariable=self.var_quiet_end, style="Dark.TEntry", width=7
        )
        self.entry_quiet_end.pack(side=tk.LEFT, padx=6)
        self._label(quiet_row, "HH:MM", muted=True).pack(side=tk.LEFT, padx=(2, 0))

        interval_row = tk.Frame(right, bg=CARD)
        interval_row.grid(row=4, column=0, sticky="w", pady=(10, 0))
        self._label(interval_row, "联网检测间隔").pack(side=tk.LEFT)
        self.spin_interval = tk.Spinbox(
            interval_row,
            from_=10,
            to=600,
            increment=5,
            textvariable=self.var_interval,
            width=5,
            bg=BG,
            fg=TEXT,
            insertbackground=TEXT,
            buttonbackground=CARD2,
            relief=tk.FLAT,
            highlightbackground=BORDER,
            highlightthickness=1,
            font=(FONT, 10),
        )
        self.spin_interval.pack(side=tk.LEFT, padx=6)
        self._label(interval_row, "秒（10–600）", muted=True).pack(side=tk.LEFT)

        tk.Frame(right, bg=BORDER, height=1).grid(
            row=5, column=0, sticky="ew", pady=(14, 8)
        )
        self._label(right, "常用操作", size=12).grid(row=6, column=0, sticky="w")

        self._button(right, "保存自动化设置", self._save_settings, primary=True).grid(
            row=7, column=0, sticky="ew", pady=(8, 6)
        )
        self._button(right, "创建桌面快捷方式", self._create_shortcut).grid(
            row=8, column=0, sticky="ew", pady=(0, 6)
        )
        self._button(right, "打开启动文件夹", self._open_startup_folder).grid(
            row=9, column=0, sticky="ew"
        )
        right_note = self._label(
            right,
            "完全退出后不会后台运行，请保持开机自启或用“最小化”。",
            muted=True,
            size=8,
        )
        right_note.configure(wraplength=360)
        right_note.grid(row=10, column=0, sticky="w", pady=(10, 0))

    def _build_advanced_tab(self) -> None:
        tab = tk.Frame(self.notebook, bg=BG)
        self.notebook.add(tab, text="  高 级  ")
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(0, weight=1)

        card = self._card(tab)
        card.grid(row=0, column=0, sticky="nsew", pady=10)
        card.grid_columnconfigure(1, weight=1)

        self._label(card, "自定义选择器（可选）", size=12).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=22, pady=(14, 2)
        )
        self._label(
            card,
            "当自动识别找不到输入框或按钮时，按浏览器 F12 复制 CSS 选择器填在这里。"
            "留空表示自动识别。",
            muted=True,
            size=8,
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=22, pady=(0, 6))

        self.selector_entries: dict[str, ttk.Entry] = {}
        selector_rows = (
            ("username", "账号输入框"),
            ("password", "密码输入框"),
            ("carrier", "运营商选择"),
            ("submit", "登录按钮"),
        )
        for index, (key, label) in enumerate(selector_rows):
            self._label(card, label).grid(
                row=2 + index, column=0, sticky="w", padx=22, pady=4
            )
            entry = ttk.Entry(card, style="Dark.TEntry")
            entry.grid(row=2 + index, column=1, sticky="ew", padx=(12, 22), pady=4)
            self.selector_entries[key] = entry

        tk.Frame(card, bg=BORDER, height=1).grid(
            row=7, column=0, columnspan=2, sticky="ew", padx=22, pady=(10, 8)
        )
        self._label(card, "维护", size=12).grid(
            row=8, column=0, columnspan=2, sticky="w", padx=22
        )
        action_row = tk.Frame(card, bg=CARD)
        action_row.grid(row=9, column=0, columnspan=2, sticky="w", padx=22, pady=(8, 0))
        self._button(action_row, "保存高级设置", self._save_settings, primary=True).pack(
            side=tk.LEFT
        )
        self._button(action_row, "清除已保存密码", self._clear_password, danger=True).pack(
            side=tk.LEFT, padx=(10, 0)
        )
        self._button(action_row, "打开配置文件夹", self._open_data_dir).pack(
            side=tk.LEFT, padx=(10, 0)
        )

        self._label(
            card,
            "本程序不会猜测学校的加密接口，而是像人一样驱动 Edge 打开认证页。"
            "因此能兼容大多数网页认证，但验证码、短信二次验证仍需手动完成。",
            muted=True,
            size=8,
        ).grid(row=10, column=0, columnspan=2, sticky="w", padx=22, pady=(12, 0))

        self._label(
            card,
            f"版本 {__version__}  ·  Python {sys.version.split()[0]}  ·  "
            "密码仅能在当前 Windows 用户下解密。",
            muted=True,
            size=8,
        ).grid(row=11, column=0, columnspan=2, sticky="w", padx=22, pady=(8, 18))

    def _check(
        self,
        parent: tk.Widget,
        text: str,
        variable: tk.BooleanVar,
        row: int,
        desc: str = "",
        command=None,
        padx: int = 22,
    ) -> None:
        check = DarkCheck(parent, text, variable, command=command, bg=CARD)
        check.grid(row=row, column=0, columnspan=2, sticky="w", padx=padx, pady=(5, 0))
        if desc:
            label = self._label(parent, desc, muted=True, size=8)
            label.configure(wraplength=380 if padx else 360)
            label.grid(
                row=row + 1,
                column=0,
                columnspan=2,
                sticky="w",
                padx=padx + 26,
                pady=(0, 2),
            )

    # ------------------------------------------------------------- 数据绑定
    def _load_form(self) -> None:
        settings = self.settings
        self.entry_username.delete(0, tk.END)
        self.entry_username.insert(0, settings.username)
        self.entry_password.delete(0, tk.END)
        self.combo_carrier.set(settings.carrier)
        self.entry_portal.delete(0, tk.END)
        self.entry_portal.insert(0, settings.portal_url)
        self.var_auto_start.set(autostart.is_enabled())
        self.var_startup_login.set(settings.startup_login)
        self.var_auto_reconnect.set(settings.auto_reconnect)
        self.var_show_browser.set(settings.show_browser)
        self.var_minimize.set(settings.minimize_on_close)
        self.var_quiet_enabled.set(settings.quiet_enabled)
        self.var_quiet_start.set(settings.quiet_start)
        self.var_quiet_end.set(settings.quiet_end)
        self.var_interval.set(str(settings.check_interval))
        for key, entry in self.selector_entries.items():
            entry.delete(0, tk.END)
            entry.insert(0, (settings.custom_selectors or {}).get(key, ""))
        self._update_password_hint()
        self._update_quiet_state()
        self._update_last_success()

    def _update_password_hint(self) -> None:
        if self.settings.password_token:
            self.password_hint.configure(text="已保存密码；留空表示不修改。")
        else:
            self.password_hint.configure(text="首次使用请填写密码。")

    def _update_last_success(self) -> None:
        value = self.settings.last_success or ""
        if not value:
            self.last_label.configure(text="上次成功：—")
            return
        try:
            display = value.replace("T", " ")
        except Exception:
            display = value
        self.last_label.configure(text=f"上次成功：{display}")

    def _toggle_password(self) -> None:
        self.entry_password.configure(show="" if self.var_show_password.get() else "●")

    def _update_quiet_state(self) -> None:
        state = tk.NORMAL if self.var_quiet_enabled.get() else tk.DISABLED
        for widget in (self.entry_quiet_start, self.entry_quiet_end):
            widget.configure(state=state)
        fg = TEXT if state == tk.NORMAL else "#C7C7CC"
        self.entry_quiet_start.configure(foreground=fg)
        self.entry_quiet_end.configure(foreground=fg)

    def _collect_settings(self) -> Settings:
        settings = self.store.load()
        settings.username = self.entry_username.get().strip()
        password = self.entry_password.get()
        if password:
            settings.set_password(password)
        settings.carrier = self.combo_carrier.get().strip() or "中国移动"
        settings.portal_url = normalize_url(self.entry_portal.get().strip())
        settings.auto_start = bool(self.var_auto_start.get())
        settings.startup_login = bool(self.var_startup_login.get())
        settings.auto_reconnect = bool(self.var_auto_reconnect.get())
        settings.show_browser = bool(self.var_show_browser.get())
        settings.minimize_on_close = bool(self.var_minimize.get())
        settings.quiet_enabled = bool(self.var_quiet_enabled.get())
        settings.quiet_start = clock_text(self.var_quiet_start.get(), "23:00")
        settings.quiet_end = clock_text(self.var_quiet_end.get(), "08:00")
        try:
            settings.check_interval = max(10, min(600, int(self.var_interval.get())))
        except (TypeError, ValueError):
            raise ConfigError("联网检测间隔需要是 10–600 的整数。")
        settings.custom_selectors = {
            key: entry.get().strip()
            for key, entry in self.selector_entries.items()
            if entry.get().strip()
        }
        return settings

    # --------------------------------------------------------------- 操作
    def _save_settings(self) -> bool:
        try:
            settings = self._collect_settings()
            settings.validate(require_password=False)
            if not settings.password_token:
                raise ConfigError("请填写校园网密码。")
        except (ConfigError, ValueError) as exc:
            self._warn("无法保存", str(exc))
            return False

        if settings.auto_start != autostart.is_enabled():
            try:
                if settings.auto_start:
                    autostart.enable()
                else:
                    autostart.disable()
            except Exception as exc:  # noqa: BLE001
                settings.auto_start = autostart.is_enabled()
                self.var_auto_start.set(settings.auto_start)
                self._warn(
                    "开机自启设置失败",
                    f"{exc}\n\n程序仍会正常保存其他设置，你可以稍后重试。",
                )

        try:
            self.store.save(settings)
        except Exception as exc:  # noqa: BLE001
            self._warn("保存失败", str(exc))
            return False
        self.settings = settings
        self.entry_password.delete(0, tk.END)
        self._update_password_hint()
        if self.monitor is not None:
            if settings.startup_login:
                self.monitor.set_armed(True)
            self.monitor.wake()
        self._set_status("paused", "设置已保存", "后台监控会按新设置继续运行。")
        self._log.info("设置已保存")
        return True

    def _do_login(self) -> None:
        if self.busy:
            return
        try:
            settings = self._collect_settings()
            settings.validate(require_password=True)
        except (ConfigError, ValueError) as exc:
            self._warn("还不能登录", str(exc))
            return
        try:
            self.store.save(settings)
            self.settings = settings
        except Exception as exc:  # noqa: BLE001
            self._warn("保存失败", str(exc))
            return
        if self.monitor is not None:
            self.monitor.set_armed(True)
            self.monitor.clear_manual_hold()
        self._set_busy(True)
        self._set_status("authenticating", "正在认证", "正在打开认证页并提交账号密码…")
        self._log.info("手动登录开始")
        threading.Thread(
            target=self._login_worker,
            args=(settings,),
            name="manual-login",
            daemon=True,
        ).start()

    def _login_worker(self, settings: Settings) -> None:
        try:
            assert self.engine is not None
            result = self.engine.login(settings, manual=True)
        except Exception as exc:  # noqa: BLE001
            self._log.exception("手动登录线程异常")
            result = AuthResult(False, f"登录线程异常：{str(exc)[:300]}")
        self.events.put(("login", result))

    def _handle_login(self, result: AuthResult) -> None:
        self._set_busy(False)
        if result.success:
            self._set_status("online", "已联网", result.message)
            if self.monitor is not None:
                self.monitor.set_armed(True)
                self.monitor.wake()
            self.settings = self.store.load()
            self._update_last_success()
            self._log.info("登录成功：%s", result.message)
            return
        self._set_status("error", "认证未成功", result.message)
        self._log.warning("登录失败：%s", result.message)
        if result.outcome is not None and result.outcome.needs_manual:
            if self.monitor is not None:
                self.monitor.hold_for_manual()
            self._set_status(
                "manual",
                "等待人工验证",
                "请点“立即登录”，在浏览器中完成验证码或短信验证。",
            )
        if self.root.state() in ("normal", "zoomed"):
            self._warn("认证未成功", result.message)

    def _do_detect(self) -> None:
        if self.busy:
            return
        self._set_busy(True)
        self._set_status("authenticating", "正在检测", "正在探测网关和常见认证页…")
        self._log.info("开始检测认证页")
        configured_url = self.entry_portal.get().strip()
        threading.Thread(
            target=self._detect_worker, args=(configured_url,), daemon=True
        ).start()

    def _detect_worker(self, configured_url: str) -> None:
        try:
            result = detect_portal(configured_url)
        except Exception as exc:  # noqa: BLE001
            self._log.exception("检测认证页异常")
            result = ProbeResult(False, detail=f"检测异常：{str(exc)[:200]}")
        self.events.put(("detect", result))

    def _handle_detect(self, result: ProbeResult) -> None:
        self._set_busy(False)
        if result.online and not result.portal_url:
            self._set_status("online", "已联网", "当前网络已经连通，无需认证。")
            self._log.info("检测结果：已经联网")
            messagebox.showinfo("网络检测", "当前已经联网，不需要认证。")
            return
        if result.portal_url:
            self.entry_portal.delete(0, tk.END)
            self.entry_portal.insert(0, result.portal_url)
            self._set_status(
                "paused",
                "已找到认证页",
                f"{safe_url(result.portal_url)}，点“立即登录”测试。",
            )
            self._log.info("检测到认证页：%s", safe_url(result.portal_url))
            return
        self._set_status("error", "未找到认证页", result.detail or "请手动粘贴认证页网址。")
        self._log.warning("未找到认证页：%s", result.detail)
        self._warn(
            "未找到认证页",
            "没有自动发现学校的认证页。\n\n"
            "请先在浏览器里打开一次校园网登录页，复制地址栏网址，"
            "粘贴到“认证页地址”，再点“立即登录”。",
        )

    def _open_portal(self) -> None:
        url = normalize_url(self.entry_portal.get().strip())
        if not url:
            self._warn("没有地址", "请先点“自动检测认证页”，或手动粘贴认证页网址。")
            return
        webbrowser.open(url)

    def _create_shortcut(self) -> None:
        try:
            link = autostart.create_desktop_shortcut()
        except Exception as exc:  # noqa: BLE001
            self._warn("创建快捷方式失败", str(exc))
            return
        messagebox.showinfo("桌面快捷方式", f"已创建：\n{link}")

    def _open_startup_folder(self) -> None:
        try:
            autostart.open_startup_folder()
        except Exception as exc:  # noqa: BLE001
            self._warn("打开失败", str(exc))

    def _open_data_dir(self) -> None:
        try:
            os.startfile(paths.data_dir())  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            self._warn("打开失败", str(exc))

    def _open_logs(self) -> None:
        try:
            os.startfile(paths.log_dir())  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            self._warn("打开失败", str(exc))

    def _clear_password(self) -> None:
        if not messagebox.askyesno(
            "清除密码",
            "确定要清除已保存的校园网密码吗？\n自动认证会暂停，直到你重新填写密码。",
        ):
            return
        try:
            self.store.update(password_token="")
        except Exception as exc:  # noqa: BLE001
            self._warn("清除失败", str(exc))
            return
        self.settings = self.store.load()
        self.entry_password.delete(0, tk.END)
        self._update_password_hint()
        if self.monitor is not None:
            self.monitor.wake()
        self._set_status("paused", "密码已清除", "请重新填写密码后再登录。")
        self._log.info("已清除保存的密码")

    # --------------------------------------------------------------- 状态
    def _start_monitor(self) -> None:
        if self._closing:
            return
        self.engine = AuthEngine(self.store, logging.getLogger("campusnet.auth"))
        self.monitor = Monitor(
            self.engine,
            self.store,
            self._on_monitor_status,
            logging.getLogger("campusnet.monitor"),
        )
        self.monitor.start()
        self._log.info("后台监控已启动")

    def _on_monitor_status(self, status: RuntimeStatus) -> None:
        self.events.put(("status", status))

    def _apply_status(self, status: RuntimeStatus) -> None:
        colors = {
            "online": GREEN,
            "quiet": PURPLE,
            "authenticating": AMBER,
            "retry": AMBER,
            "manual": AMBER,
            "error": RED,
            "paused": MUTED,
            "setup": CYAN,
        }
        tints = {
            "online": "#E8F8EE",
            "quiet": "#F4ECFB",
            "authenticating": "#FFF4E5",
            "retry": "#FFF4E5",
            "manual": "#FFF4E5",
            "error": "#FDECEA",
            "paused": "#EFEFF4",
            "setup": "#E7F4FD",
        }
        color = colors.get(status.state, MUTED)
        self.state_dot.itemconfigure(self.state_dot_id, fill=color)
        self.state_label.configure(text=status.text)
        detail = (status.detail or "").replace("，", "，\n").replace("；", "；\n")
        self.detail_label.configure(text=detail.rstrip("\n"))
        self.header_pill.set(
            status.text, color, tints.get(status.state, "#EFEFF4")
        )

    def _set_status(self, state: str, text: str, detail: str = "") -> None:
        self._apply_status(RuntimeStatus(state, text, detail))

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = tk.DISABLED if busy else tk.NORMAL
        for button in (self.button_login, self.button_detect):
            button.configure(state=state)
        self.button_login.configure(
            text="正在处理…" if busy else "立即登录",
            bg="#7AB8FF" if busy else ACCENT,
        )

    # --------------------------------------------------------------- 日志
    def _setup_logging(self) -> None:
        self._log = setup_logging(self.events)

    def _append_log(self, level: int, message: str) -> None:
        tag = "info"
        if level >= logging.ERROR:
            tag = "error"
        elif level >= logging.WARNING:
            tag = "warning"
        elif "成功" in message or "已联网" in message:
            tag = "success"
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, message + "\n", tag)
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > 600:
            self.log_text.delete("1.0", f"{lines - 400}.0")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _drain_events(self) -> None:
        if self._closing:
            return
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            kind = event[0]
            try:
                if kind == "log":
                    self._append_log(event[1], event[2])
                elif kind == "status":
                    self._apply_status(event[1])
                elif kind == "login":
                    self._handle_login(event[1])
                elif kind == "detect":
                    self._handle_detect(event[1])
            except Exception:
                self._log.exception("处理界面事件失败")
        self.root.after(200, self._drain_events)

    # --------------------------------------------------------------- 窗口
    def _center_window(self) -> None:
        width = round(940 * self.ui_scale)
        # 字体随 DPI 放大，但固定内边距不会；高度只补一点点，
        # 避免 125% 下窗口被拉得过高、卡片里出现大片空白。
        height = round(690 + 70 * max(0.0, self.ui_scale - 1.0) / 0.25)
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = min(width, screen_w - 40)
        height = min(height, screen_h - 80)
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _poll_show_request(self) -> None:
        if self._closing:
            return
        try:
            if SingleInstance.consume_show_request():
                self.background = False
                self._show_window()
        except Exception:
            pass
        self.root.after(800, self._poll_show_request)

    def _show_window(self) -> None:
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(350, lambda: self.root.attributes("-topmost", False))
            self.root.focus_force()
        except Exception:
            pass

    def _on_close(self) -> None:
        if self._closing:
            return
        if self.var_minimize.get():
            self.root.iconify()
            self._log.info("窗口已最小化，后台监控继续运行")
            return
        self._quit()

    def _quit(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            if self.monitor is not None:
                self.monitor.stop()
        except Exception:
            pass
        self.root.destroy()

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Control-Return>", lambda _e: self._do_login())
        self.root.bind("<Control-s>", lambda _e: self._save_settings())
        self.root.bind("<F5>", lambda _e: self._do_detect())

    def _warn(self, title: str, message: str) -> None:
        try:
            messagebox.showwarning(title, message, parent=self.root)
        except Exception:
            pass

    def _report_callback_exception(self, exc_type, exc_value, exc_tb) -> None:
        self._log.error("界面异常", exc_info=(exc_type, exc_value, exc_tb))
        try:
            messagebox.showerror("程序异常", f"{exc_type.__name__}: {exc_value}", parent=self.root)
        except Exception:
            pass


def enable_dpi_awareness() -> None:
    """让 Tk 直接按系统 DPI 渲染，避免 Windows 位图缩放导致的模糊。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=APP_TITLE)
    parser.add_argument("--background", action="store_true", help="启动后隐藏主窗口")
    args = parser.parse_args(argv)

    single = SingleInstance()
    if not single.acquire():
        SingleInstance.request_show()
        return 0

    enable_dpi_awareness()
    root = tk.Tk()
    try:
        app = CampusNetApp(root, background=args.background)
        root.mainloop()
        del app
    except Exception:
        logging.getLogger("campusnet").exception("程序启动失败")
        try:
            messagebox.showerror("启动失败", "程序启动失败，详情见日志文件。")
        except Exception:
            pass
        return 1
    finally:
        single.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
