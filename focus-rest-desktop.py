"""Focus & Nghỉ mắt — local Windows desktop focus timer and activity dashboard.

The optional activity tracker stores only foreground process names and aggregate
seconds. It never captures window titles, typed text, screenshots, or click data.
"""
from __future__ import annotations

import csv
import calendar as calendar_module
import ctypes
import json
import math
import os
import sqlite3
import sys
import time
import tkinter as tk
from datetime import date, datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

APP_NAME = "Focus & Nghi mat"
DB_DIR = Path(os.environ.get("APPDATA", Path.home())) / "FocusNghiMat"
DB_PATH = DB_DIR / "focus.db"
BG = "#111117"
CARD = "#191a22"
CARD2 = "#24252f"
TEXT = "#f0f1f7"
MUTED = "#9698a8"
GREEN = "#6976f5"
GREEN_LEVELS = ("#292a35", "#353c73", "#4654b4", "#5867dd", "#8390ff")
STROKE = "#30313d"
ICON_NAMES = {
    "clock": "clock", "play": "play", "pause": "pause", "rotate": "rotate",
    "skip": "skip", "eye": "eye", "target": "target", "chart": "chart",
    "download": "download", "trash": "trash", "check": "check",
    "calendar": "calendar", "settings": "settings", "plus": "plus", "x": "x",
    "back": "back",
}
ICON_TONES = {GREEN: "accent", MUTED: "muted", TEXT: "light"}
ICON_SIZE_OPTIONS = (16, 17, 19, 22)
_ICON_IMAGES = {}
TIMER_PRESETS = {
    "Pomodoro · 25 / 5": (25, 5, 20),
    "Nhịp cân bằng · 50 / 10": (50, 10, 30),
    "Tập trung sâu · 75 / 15": (75, 15, 30),
    "Phiên ngắn · 12 / 3": (12, 3, 15),
    "Tùy chỉnh": None,
}


def icon_image(master, name: str, color: str = TEXT, size: int = 18):
    """Load an official icon asset, rasterized from its original SVG."""
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    icon_dir = root / "icons" if getattr(sys, "frozen", False) else root / "assets" / "icons" / "png"
    tone = ICON_TONES.get(color, "light")
    size = min(ICON_SIZE_OPTIONS, key=lambda item: abs(item - size))
    key = (name, tone, size)
    if key not in _ICON_IMAGES:
        filename = f"{ICON_NAMES[name]}-{tone}-{size}.png"
        _ICON_IMAGES[key] = tk.PhotoImage(master=master, file=str(icon_dir / filename))
    return _ICON_IMAGES[key]


def draw_icon(canvas: tk.Canvas, name: str, color: str = TEXT, size: int = 18):
    """Place an official icon asset on a canvas without redrawing its paths."""
    size = min(ICON_SIZE_OPTIONS, key=lambda item: abs(item - size))
    canvas.delete("all")
    canvas.configure(width=size, height=size)
    canvas.create_image(size // 2, size // 2, image=icon_image(canvas, name, color, size))


def get_foreground_app() -> str | None:
    """Return only the executable name of the foreground window on Windows."""
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                                                        ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value or pid.value == os.getpid():
            return None
        # Do not count lock/sign-in surfaces as work applications.
        process = kernel32.OpenProcess(0x1000, False, pid.value)
        if not process:
            return None
        try:
            size = ctypes.c_ulong(32768)
            buf = ctypes.create_unicode_buffer(size.value)
            if not kernel32.QueryFullProcessImageNameW(process, 0, buf, ctypes.byref(size)):
                return None
            name = os.path.basename(buf.value).lower()
            if name in {"lockapp.exe", "logonui.exe", "shellexperiencehost.exe"}:
                return None
            return name or None
        finally:
            kernel32.CloseHandle(process)
    except Exception:
        return None


def idle_seconds() -> float:
    if sys.platform != "win32":
        return 9999.0
    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    try:
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return 9999.0
        ticks = ctypes.windll.kernel32.GetTickCount()
        return ((ticks - info.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return 9999.0


class FocusApp:
    def _read_duration_setting(self, key: str, default: int) -> int:
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        try:
            return min(240, max(1, int(row[0]))) if row else default
        except (TypeError, ValueError):
            return default

    def _phase_duration(self, phase: str) -> int:
        minutes = {"focus": self.focus_minutes, "short": self.short_break_minutes,
                   "long": self.long_break_minutes}.get(phase)
        return 20 if phase == "eye" else minutes * 60

    def _read_string_setting(self, key: str, default: str) -> str:
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def _step_duration(self, step: int) -> int:
        if 0 <= step < len(self.plan_blocks):
            return self.plan_blocks[step]["seconds"]
        return 0

    @staticmethod
    def _clock_time(timestamp):
        return datetime.fromtimestamp(timestamp).strftime("%H:%M")

    def _phase_finish_time(self, step: int) -> str:
        now = time.time()
        if step < self.timeline_step:
            return "Đã qua trong lịch này"
        seconds = max(0, self.phase_seconds * (1 - self._current_phase_progress()))
        if step > self.timeline_step:
            seconds += sum(self._step_duration(i)
                           for i in range(self.timeline_step + 1, step + 1))
        return self._clock_time(now + seconds)

    def _cycle_finish_time(self) -> str:
        seconds = max(0, self.phase_seconds * (1 - self._current_phase_progress()))
        if self.phase == "eye" and self.eye_resume_state:
            seconds += self.eye_resume_state[2]
        if self.timeline_step < len(self.plan_blocks) - 1:
            seconds += sum(self._step_duration(i)
                           for i in range(self.timeline_step + 1, len(self.plan_blocks)))
        return self._clock_time(time.time() + seconds)

    def _default_plan(self):
        phases = ("focus", "short", "focus", "short", "focus", "short", "focus", "long")
        return [{"phase": phase, "seconds": self._phase_duration(phase)} for phase in phases]

    def _load_plan(self):
        row = self.db.execute("SELECT value FROM settings WHERE key='timeline_blocks'").fetchone()
        if row:
            try:
                blocks = json.loads(row[0])
                valid = [
                    {"phase": item["phase"], "seconds": int(item["seconds"])}
                    for item in blocks
                    if isinstance(item, dict)
                    and item.get("phase") in ("focus", "short", "long")
                    and 60 <= int(item.get("seconds", 0)) <= 14400
                ]
                if valid:
                    return valid[:64]
            except (TypeError, ValueError, KeyError, json.JSONDecodeError):
                pass
        blocks = self._default_plan()
        self._save_plan(blocks)
        return blocks

    def _save_plan(self, blocks=None):
        if blocks is not None:
            self.plan_blocks = blocks
        self._save_setting("timeline_blocks", json.dumps(self.plan_blocks))
        self.db.commit()

    def _refresh_plan_durations(self):
        durations = {"focus": self.focus_minutes * 60,
                     "short": self.short_break_minutes * 60,
                     "long": self.long_break_minutes * 60}
        for block in self.plan_blocks:
            block["seconds"] = durations[block["phase"]]
        self._save_plan()

    def _activate_plan_block(self, index, reset=True):
        self.timeline_step = max(0, min(index, len(self.plan_blocks) - 1))
        block = self.plan_blocks[self.timeline_step]
        self.phase = block["phase"]
        self.phase_seconds = block["seconds"]
        if reset:
            self.remaining = self.phase_seconds
            self.timeline_tick_base = 0.0
            self.timeline_tick_started_at = None
        self._render_timer(force_redraw=True)

    def _plan_finish_timestamp(self):
        remaining = max(0, self.phase_seconds * (1 - self._current_phase_progress()))
        if self.phase == "eye" and self.eye_resume_state:
            remaining += self.eye_resume_state[2]
        remaining += sum(block["seconds"] for block in self.plan_blocks[self.timeline_step + 1:])
        return time.time() + remaining

    def _save_setting(self, key: str, value: str):
        self.db.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def _save_tracked_apps(self):
        self._save_setting("tracked_apps", json.dumps(self.tracked_apps, ensure_ascii=False))
        self.db.execute("DELETE FROM settings WHERE key='tracked_app'")
        self.db.commit()

    def _apply_dark_titlebar(self, window=None):
        if sys.platform != "win32":
            return
        try:
            window = window or self.root
            window.update_idletasks()
            dwm = ctypes.windll.dwmapi
            hwnd = ctypes.c_void_p(window.winfo_id())
            dwm.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                                  ctypes.c_void_p, ctypes.c_uint]
            dwm.DwmSetWindowAttribute.restype = ctypes.c_long
            dark = ctypes.c_int(1)
            result = dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
            if result != 0:
                dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(dark), ctypes.sizeof(dark))
            for attribute, color in ((34, 0x00221A19), (35, 0x00221A19), (36, 0x00F7F1F0)):
                value = ctypes.c_uint(color)
                dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
            if window is self.root:
                self.root.iconphoto(True, icon_image(self.root, "clock", GREEN, 22))
        except (AttributeError, OSError):
            pass

    def _dialog_shell(self, dialog, title):
        dialog.title(title)
        dialog.overrideredirect(True)
        dialog.configure(bg=BG)
        dialog.resizable(False, False)
        dialog.transient(self.root)
        shell = tk.Frame(dialog, bg=BG, highlightthickness=1,
                         highlightbackground=STROKE)
        shell.pack(fill="both", expand=True)
        header = tk.Frame(shell, bg=BG, height=36)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, image=icon_image(dialog, "clock", GREEN, 16),
                 bg=BG).pack(side="left", padx=(12, 7))
        title_label = tk.Label(header, text=title, bg=BG, fg=MUTED,
                               font=("Segoe UI", 9, "bold"), cursor="fleur")
        title_label.pack(side="left", fill="y")
        close = tk.Button(header, text="×", command=dialog.destroy,
                          relief="flat", bd=0, width=5, bg=BG, fg=TEXT,
                          activebackground="#b83f52", activeforeground=TEXT,
                          highlightthickness=0, cursor="hand2",
                          font=("Segoe UI", 12))
        close.pack(side="right", fill="y")
        tk.Frame(shell, bg=STROKE, height=1).pack(fill="x")

        def begin_drag(event):
            dialog._drag_offset = (event.x_root - dialog.winfo_x(),
                                   event.y_root - dialog.winfo_y())

        def drag(event):
            offset = getattr(dialog, "_drag_offset", None)
            if offset:
                dialog.geometry(f"+{event.x_root - offset[0]}+{event.y_root - offset[1]}")

        for widget in (header, title_label):
            widget.bind("<ButtonPress-1>", begin_drag)
            widget.bind("<B1-Motion>", drag)
        return shell

    def _show_modal_dialog(self, dialog):
        # Map and raise custom borderless dialogs before grabbing input. Grabbing
        # an unmapped Toplevel can make the owner feel frozen on some Windows
        # builds if the dialog is not raised above its owner first.
        dialog.deiconify()
        dialog.lift(self.root)
        dialog.attributes("-topmost", True)
        dialog.focus_force()
        dialog.grab_set()

        def settle_dialog_stack():
            if dialog.winfo_exists():
                dialog.attributes("-topmost", False)
                # Borderless transient windows can otherwise fall behind an
                # overrideredirect owner after the temporary topmost lift.
                dialog.lift(self.root)
                dialog.focus_force()

        dialog.after(180, settle_dialog_stack)

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Clocktime")
        self.root.overrideredirect(True)
        self.root.geometry("1180x886+100+80")
        self.root.minsize(960, 826)
        self.root.configure(bg=BG)
        self.window_maximized = False
        self.restore_geometry = None
        self.drag_offset = None
        DB_DIR.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(DB_PATH)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS activity (
                day TEXT NOT NULL, app TEXT NOT NULL, seconds INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(day, app));
            CREATE TABLE IF NOT EXISTS target_activity (
                day TEXT NOT NULL, app TEXT NOT NULL, seconds INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(day, app));
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS focus_sessions (
                id INTEGER PRIMARY KEY, started TEXT NOT NULL, day TEXT NOT NULL,
                seconds INTEGER NOT NULL, completed INTEGER NOT NULL DEFAULT 0);
        """)
        self.db.commit()
        saved_apps = self.db.execute("SELECT value FROM settings WHERE key='tracked_apps'").fetchone()
        if saved_apps:
            try:
                values = json.loads(saved_apps[0])
                self.tracked_apps = list(dict.fromkeys(
                    item for item in values if isinstance(item, str) and item.strip()))
            except (TypeError, json.JSONDecodeError):
                self.tracked_apps = []
        else:
            saved_target = self.db.execute("SELECT value FROM settings WHERE key='tracked_app'").fetchone()
            self.tracked_apps = [saved_target[0]] if saved_target and saved_target[0] else []
        self.db.execute("DELETE FROM settings WHERE key='tracked_app'")
        self._save_tracked_apps()
        self.last_foreground_app = None
        self.current_foreground_app = None
        self.last_heatmap_refresh_minute = None
        self.tracking = False  # Never silently resume system-wide monitoring.
        self.phase = "focus"
        self.focus_minutes = self._read_duration_setting("focus_minutes", 50)
        self.short_break_minutes = self._read_duration_setting("short_break_minutes", 10)
        self.long_break_minutes = self._read_duration_setting("long_break_minutes", 30)
        self.timer_preset = self._read_string_setting("timer_preset", "Nhịp cân bằng · 50 / 10")
        if self.timer_preset not in TIMER_PRESETS:
            self.timer_preset = "Nhịp cân bằng · 50 / 10"
        saved_preset = TIMER_PRESETS[self.timer_preset]
        if saved_preset is not None:
            self.focus_minutes, self.short_break_minutes, self.long_break_minutes = saved_preset
            self._save_setting("focus_minutes", str(self.focus_minutes))
            self._save_setting("short_break_minutes", str(self.short_break_minutes))
            self._save_setting("long_break_minutes", str(self.long_break_minutes))
        self._save_setting("timer_preset", self.timer_preset)
        self.db.commit()
        self.phase_seconds = self._phase_duration(self.phase)
        self.plan_blocks = self._load_plan()
        self.timeline_step = 0
        self.phase = self.plan_blocks[0]["phase"]
        self.phase_seconds = self.plan_blocks[0]["seconds"]
        self.eye_resume_state = None
        self.clock_after = None
        self.hovered_phase = None
        self.gradient_items = []
        self.edge_fade_items = []
        self.gradient_started_at = None
        self.phase_tooltip = None
        self.remaining = self.phase_seconds
        self.timer_running = False
        self.timer_after = None
        self.timeline_animation_after = None
        self.timeline_key = None
        self.timeline_items = {}
        self.timer_items = {}
        self.cycle_segment_items = []
        self.timeline_content_width = 0
        self.timeline_segment_widths = []
        self.timeline_tick_base = 0.0
        self.timeline_tick_started_at = None
        self.phase_pulse = 0.0
        self.phase_pulse_started_at = None
        self.phase_pulse_after = None
        self.tracker_after = None
        self.last_sample = time.monotonic()
        self.focus_started = None
        self.focus_elapsed = 0
        self.eye_reminded = False
        self.focus_count_today = self._focus_count_today()
        self._style()
        self._build()
        self._apply_dark_titlebar()
        self._render_timer()
        self._refresh_dashboard()
        self._tracker_tick()
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.bind("<Map>", self._restore_borderless_window, add="+")

    def _style(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=CARD2, background=CARD2,
                        foreground=TEXT, arrowcolor=GREEN)
        style.map("TCombobox", fieldbackground=[("readonly", "#30313d")],
                  foreground=[("readonly", TEXT)], selectbackground=[("readonly", "#30313d")],
                  selectforeground=[("readonly", TEXT)])
        style.configure("TProgressbar", troughcolor=CARD2, background=GREEN,
                        bordercolor=CARD2, lightcolor=GREEN, darkcolor=GREEN)
        style.configure("TCombobox", padding=7, arrowsize=14)

    def _button(self, parent, text, command, primary=False, icon=None):
        bg = GREEN if primary else CARD2
        fg = "#ffffff" if primary else TEXT
        options = {}
        if icon:
            options = {"image": icon_image(parent, icon, TEXT, 16), "compound": "left"}
        button = tk.Button(parent, text=text, command=command, relief="flat",
                           bd=0, padx=14, pady=8, cursor="hand2", bg=bg, fg=fg,
                           activebackground="#7f8aff" if primary else "#30313d",
                           activeforeground=fg, highlightthickness=1,
                           highlightbackground=bg, highlightcolor=GREEN,
                           font=("Segoe UI", 10, "bold"), **options)
        if icon:
            button.icon_name = icon
            button.tooltip_text = {
                "rotate": "Đặt lại đồng hồ",
                "skip": "Chuyển pha",
                "back": "Quay về pha trước",
                "check": "Đổi app theo dõi",
                "plus": "Thêm app đang mở",
                "settings": "Tùy chỉnh thời lượng",
                "clock": "Đặt giờ kết thúc phiên",
                "eye": "Nghỉ mắt 20 giây",
                "x": "Bỏ app khỏi danh sách",
                "download": "Xuất CSV",
                "trash": "Xóa lịch sử",
            }.get(icon, text or icon)
            button.bind("<Enter>", lambda _event, item=button: self._schedule_tooltip(item))
            button.bind("<Leave>", lambda _event: self._hide_tooltip())
        return button

    def _schedule_tooltip(self, widget):
        self._hide_tooltip()
        self.tooltip_after = self.root.after(550, lambda: self._show_tooltip(widget))

    def _show_tooltip(self, widget):
        self.tooltip_after = None
        if not widget.winfo_exists():
            return
        tip = tk.Toplevel(self.root)
        tip.overrideredirect(True)
        tip.configure(bg=TEXT)
        tk.Label(tip, text=widget.tooltip_text, bg=TEXT, fg=BG,
                 font=("Segoe UI", 9), padx=8, pady=4).pack()
        tip.geometry(f"+{widget.winfo_rootx()}+{widget.winfo_rooty() + widget.winfo_height() + 5}")
        self.tooltip_window = tip

    def _hide_tooltip(self):
        if getattr(self, "tooltip_after", None):
            self.root.after_cancel(self.tooltip_after)
            self.tooltip_after = None
        if getattr(self, "tooltip_window", None):
            self.tooltip_window.destroy()
            self.tooltip_window = None

    def _card(self, parent, padx=20, pady=14):
        return tk.Frame(parent, bg=CARD, padx=padx, pady=pady,
                        highlightthickness=1, highlightbackground=STROKE)

    def _heading(self, parent, icon, title):
        row = tk.Frame(parent, bg=parent.cget("bg"))
        row.pack(fill="x")
        symbol = tk.Canvas(row, bg=row.cget("bg"), highlightthickness=0)
        symbol.pack(side="left", padx=(0, 8))
        draw_icon(symbol, icon, GREEN, 19)
        tk.Label(row, text=title, bg=row.cget("bg"), fg=TEXT,
                 font=("Segoe UI", 12, "bold")).pack(side="left")
        return row

    def _build(self):
        titlebar = tk.Frame(self.root, bg=BG, height=36)
        titlebar.pack(fill="x")
        titlebar.pack_propagate(False)
        title = tk.Frame(titlebar, bg=BG, cursor="fleur")
        title.pack(side="left", fill="both", expand=True)
        tk.Label(title, image=icon_image(self.root, "clock", GREEN, 17),
                 bg=BG).pack(side="left", padx=(14, 8))
        tk.Label(title, text="Clocktime", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9, "bold"), cursor="fleur").pack(side="left")
        for widget in (titlebar, title, *title.winfo_children()):
            widget.bind("<ButtonPress-1>", self._begin_window_drag)
            widget.bind("<B1-Motion>", self._drag_window)
            widget.bind("<Double-Button-1>", lambda _event: self._toggle_maximize())
        controls = tk.Frame(titlebar, bg=BG)
        controls.pack(side="right", fill="y")
        self.maximize_button = None
        window_button_style = {
            "relief": "flat", "bd": 0, "width": 5, "bg": BG, "fg": TEXT,
            "activebackground": CARD2, "activeforeground": TEXT,
            "highlightthickness": 0, "cursor": "hand2", "font": ("Segoe UI", 10),
        }
        tk.Button(controls, text="−", command=self._minimize_window,
                  **window_button_style).pack(side="left", fill="y")
        self.maximize_button = tk.Button(controls, text="□", command=self._toggle_maximize,
                                         **window_button_style)
        self.maximize_button.pack(side="left", fill="y")
        close_button_style = {**window_button_style, "width": 6,
                              "activebackground": "#b83f52"}
        tk.Button(controls, text="×", command=self._close,
                  **close_button_style).pack(side="left", fill="y")
        tk.Frame(self.root, bg=STROKE, height=1).pack(fill="x")

        outer = tk.Frame(self.root, bg=BG, padx=32, pady=24)
        outer.pack(fill="both", expand=True)
        self.page = outer

        main_row = tk.Frame(outer, bg=BG)
        main_row.pack(fill="x", pady=(0, 12))
        main_row.columnconfigure(0, weight=7, uniform="dashboard")
        main_row.columnconfigure(1, weight=4, uniform="dashboard")

        timer = self._card(main_row, padx=22, pady=18)
        timer.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        self.timeline_card = timer
        self._heading(timer, "target", "Phiên làm việc")
        setup_row = tk.Frame(timer, bg=CARD)
        setup_row.pack(anchor="w", fill="x", pady=(12, 0))
        tk.Label(setup_row, text="NHỊP", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(side="left", padx=(0, 10))
        self.preset = tk.StringVar()
        if self.timer_preset not in TIMER_PRESETS:
            self.timer_preset = "Tùy chỉnh"
        self.preset.set(self.timer_preset)
        preset_menu = tk.Menu(self.root, tearoff=0, bg=CARD2, fg=TEXT,
                              activebackground=GREEN, activeforeground="#ffffff",
                              bd=0, borderwidth=0, relief="flat",
                              activeborderwidth=0,
                              font=("Segoe UI", 10))
        for preset_name in TIMER_PRESETS:
            preset_menu.add_command(label=preset_name,
                                    command=lambda value=preset_name: self._choose_preset(value))
        self.preset_menu = preset_menu
        self.preset_display = tk.StringVar(value=f"{self.timer_preset}   ▾")
        self.preset.trace_add("write", lambda *_: self.preset_display.set(
            f"{self.preset.get()}   ▾"))
        self.preset_button = tk.Button(
            setup_row, textvariable=self.preset_display, command=self._show_preset_menu,
            anchor="w", width=29, padx=12, pady=8,
            bg=CARD2, fg=TEXT, activebackground="#30313d", activeforeground=TEXT,
            relief="flat", bd=0, highlightthickness=1,
            highlightbackground=STROKE, highlightcolor=GREEN,
            cursor="hand2", font=("Segoe UI", 9, "bold"))
        self.preset_button.pack(side="left", padx=(0, 8))
        self.duration_button = self._button(setup_row, "", self._open_duration_settings,
                                            icon="settings")
        self.duration_button.config(padx=10, pady=8, highlightbackground=STROKE)
        self.duration_button.pack(side="left")
        plan_tools = tk.Frame(setup_row, bg=CARD)
        plan_tools.pack(side="right")
        self.remove_cycle_button = self._button(plan_tools, "−", self._remove_plan_pair)
        self.remove_cycle_button.config(padx=10, pady=7)
        self.remove_cycle_button.tooltip_text = "Bỏ cặp tập trung + nghỉ cuối"
        self.remove_cycle_button.pack(side="left", padx=(0, 5))
        self.add_cycle_button = self._button(
            plan_tools, "+", lambda: self._add_plan_blocks(("focus", "short")),
            primary=True)
        self.add_cycle_button.config(padx=11, pady=7)
        self.add_cycle_button.tooltip_text = "Thêm một cặp tập trung + nghỉ"
        self.add_cycle_button.pack(side="left")
        timeline_wrap = tk.Frame(timer, bg=CARD)
        timeline_wrap.pack(fill="x", pady=(9, 0))
        self.timer_canvas = tk.Canvas(timeline_wrap, bg=CARD, height=59,
                                      highlightthickness=0)
        self.timer_canvas.pack(fill="x")
        self.timer_canvas.bind("<Configure>", lambda _event: self._draw_timer_bar())
        cycle_wrap = tk.Frame(timeline_wrap, bg=CARD)
        cycle_wrap.pack(fill="x", pady=(4, 0))
        self.cycle_label = tk.Label(cycle_wrap, text="CHU KỲ", bg=CARD, fg=MUTED,
                                    anchor="w", font=("Segoe UI", 8, "bold"))
        self.cycle_label.pack(fill="x", pady=(0, 2))
        self.timeline_canvas = tk.Canvas(cycle_wrap, bg=CARD, height=40,
                                         highlightthickness=0, xscrollincrement=24)
        self.timeline_canvas.pack(fill="x")
        self.timeline_scrollbar = tk.Canvas(
            cycle_wrap, height=10, bg=CARD, highlightthickness=0, bd=0,
            cursor="hand2")
        self.timeline_scrollbar.pack(fill="x", pady=(3, 0))
        self.timeline_scrollbar.bind("<Configure>", lambda _event: self._draw_timeline_scrollbar())
        self.timeline_scrollbar.bind("<Button-1>", self._timeline_scrollbar_press)
        self.timeline_scrollbar.bind("<B1-Motion>", self._timeline_scrollbar_drag)
        self.timeline_scrollbar.bind("<ButtonRelease-1>", self._timeline_scrollbar_release)
        self.timeline_canvas.bind("<MouseWheel>", self._timeline_mousewheel)
        self.timeline_canvas.bind("<Button-4>", lambda _event: self._timeline_mousewheel_delta(-1))
        self.timeline_canvas.bind("<Button-5>", lambda _event: self._timeline_mousewheel_delta(1))
        self.timeline_canvas.bind("<Configure>", lambda _event: self._draw_timeline())
        self.plan_summary = tk.Label(timer, text="", bg=CARD, fg=MUTED,
                                     anchor="e", font=("Segoe UI", 9))
        self.plan_summary.pack(fill="x", pady=(2, 0))
        controls = tk.Frame(timer, bg=CARD)
        controls.pack(fill="x", pady=(10, 0))
        control_group = tk.Frame(controls, bg=CARD)
        control_group.pack(anchor="center")
        self.start_button = self._button(control_group, "Bắt đầu", self._toggle_timer, True, "play")
        self.start_button.pack(side="left")
        self._button(control_group, "", self._reset_timer, icon="rotate").pack(side="left", padx=(26, 18))
        self._button(control_group, "", self._previous_phase, icon="back").pack(side="left", padx=(0, 14))
        self._button(control_group, "", self._skip_phase, icon="skip").pack(side="left", padx=(0, 26))
        self._button(control_group, "", self._start_eye_break, icon="eye").pack(side="left")
        self.eye_hint = tk.Label(timer, bg=CARD, fg=GREEN, anchor="w", font=("Segoe UI", 9))

        dashboard = self._card(main_row, padx=20, pady=18)
        dashboard.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        self.tracking_card = dashboard
        usage_head = self._heading(dashboard, "chart", "Hôm nay")
        self.tracker_button = self._button(usage_head, "",
                                           self._toggle_tracking, icon="target")
        self.tracker_button.pack(side="right")
        self.target_button = self._button(usage_head, "", self._select_target_app, icon="plus")
        self.target_button.pack(side="right", padx=(0, 7))
        for button in (self.tracker_button, self.target_button):
            button.config(padx=7, pady=5, bg=CARD, activebackground=CARD2,
                          highlightthickness=0)
        stats = tk.Frame(dashboard, bg=CARD)
        stats.pack(fill="x", pady=(14, 0))
        focus_row = tk.Frame(stats, bg=CARD)
        focus_row.pack(fill="x", pady=(0, 12))
        tk.Label(focus_row, text="TẬP TRUNG HÔM NAY", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(side="left")
        self.focus_total = tk.Label(focus_row, bg=CARD, fg=TEXT,
                                    anchor="e", font=("Segoe UI", 10, "bold"))
        self.focus_total.pack(side="right")
        self.active_total = tk.Canvas(stats, bg=CARD, height=32, highlightthickness=0)
        self.active_total.pack(fill="x")
        self.active_total.bind("<Configure>", lambda _event: self._draw_daily_goal())
        self.tracked_apps_frame = tk.Frame(dashboard, bg=CARD)
        self.tracked_apps_frame.pack(fill="x", pady=(12, 0))

        heat = self._card(outer, padx=22, pady=16)
        heat.pack(fill="x")
        self.heat_card = heat
        heat_head = self._heading(heat, "calendar", "Lịch hoạt động")
        tk.Label(heat_head, text=self._date_label(), bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=(10, 0))
        self.clock_label = tk.Label(heat_head, text="", bg=CARD, fg="#ffffff",
                                    font=("Segoe UI", 11, "bold"))
        self.clock_label.pack(side="left", padx=(10, 0))
        self._tick_clock()
        self.heat_range = "1 tháng"
        range_group = tk.Frame(heat_head, bg=CARD)
        range_group.pack(side="right")
        self.range_buttons = {}
        for label in ("1 tuần", "1 tháng", "3 tháng"):
            button = tk.Button(range_group, text=label,
                               command=lambda value=label: self._set_heat_range(value),
                               relief="flat", bd=0, padx=9, pady=5, cursor="hand2",
                               font=("Segoe UI", 9, "bold"), highlightthickness=0)
            button.pack(side="left", padx=2)
            self.range_buttons[label] = button
        self.heat_canvas = tk.Canvas(heat, bg=CARD, height=320, highlightthickness=0)
        self.heat_canvas.pack(fill="x", pady=(10, 2))
        self.heat_canvas.bind("<Configure>", lambda _event: self._draw_heatmap())
        self.heat_canvas.bind("<Leave>", lambda _event: self.range_label.config(text=self.range_summary))
        actions = tk.Frame(heat, bg=CARD)
        actions.pack(fill="x")
        self.range_label = tk.Label(actions, bg=CARD, fg=MUTED, font=("Segoe UI", 9))
        self.range_label.pack(side="left", pady=6)
        self._button(actions, "", self._export_csv, icon="download").pack(side="right")
        self._button(actions, "", self._clear_data, icon="trash").pack(side="right", padx=7)
        legend = tk.Frame(actions, bg=CARD)
        legend.pack(side="right", padx=(0, 14))
        tk.Label(legend, text="Ít", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8)).pack(side="left", padx=(0, 5))
        for shade in GREEN_LEVELS:
            mark = tk.Canvas(legend, width=11, height=11, bg=CARD, highlightthickness=0)
            mark.pack(side="left", padx=1)
            mark.create_rectangle(1, 1, 10, 10, fill=shade, outline="")
        tk.Label(legend, text="Nhiều", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8)).pack(side="left", padx=(5, 0))
        self._set_heat_range(self.heat_range)

    def _begin_window_drag(self, event):
        if self.window_maximized:
            return
        self.drag_offset = (event.x_root - self.root.winfo_x(),
                            event.y_root - self.root.winfo_y())

    def _drag_window(self, event):
        if self.drag_offset and not self.window_maximized:
            x = event.x_root - self.drag_offset[0]
            y = event.y_root - self.drag_offset[1]
            self.root.geometry(f"+{x}+{y}")

    def _toggle_maximize(self):
        if self.window_maximized:
            if self.restore_geometry:
                self.root.geometry(self.restore_geometry)
            self.window_maximized = False
            self.maximize_button.config(text="□")
            return
        self.restore_geometry = self.root.geometry()
        if sys.platform == "win32":
            class Rect(ctypes.Structure):
                _fields_ = [(name, ctypes.c_long) for name in ("left", "top", "right", "bottom")]
            work = Rect()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0):
                x, y = work.left, work.top
                width, height = work.right - work.left, work.bottom - work.top
            else:
                x = y = 0
                width, height = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        else:
            x = y = 0
            width, height = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.window_maximized = True
        self.maximize_button.config(text="❐")

    def _minimize_window(self):
        self.root.overrideredirect(False)
        self.root.iconify()

    def _restore_borderless_window(self, event):
        if event.widget is self.root and self.root.state() == "normal":
            self.root.after_idle(lambda: self.root.overrideredirect(True))

    def _show_preset_menu(self):
        x = self.preset_button.winfo_rootx()
        y = self.preset_button.winfo_rooty() + self.preset_button.winfo_height()
        try:
            self.preset_menu.tk_popup(x, y)
        finally:
            self.preset_menu.grab_release()

    def _choose_preset(self, preset_name):
        self.preset.set(preset_name)
        self._apply_preset()

    def _tick_clock(self):
        if not self.clock_label.winfo_exists():
            return
        self.clock_label.config(text=datetime.now().strftime("%H:%M"))
        self.clock_after = self.root.after(1000, self._tick_clock)
        self._update_timeline_values()

    @staticmethod
    def _date_label():
        weekdays = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")
        months = ("tháng 1", "tháng 2", "tháng 3", "tháng 4", "tháng 5", "tháng 6",
                  "tháng 7", "tháng 8", "tháng 9", "tháng 10", "tháng 11", "tháng 12")
        today = date.today()
        return f"{weekdays[today.weekday()]}, {today.day} {months[today.month - 1]} {today.year}"

    def _apply_preset(self, _event=None):
        selected = self.preset.get()
        values = TIMER_PRESETS.get(selected)
        if values is None:
            self._open_duration_settings(initial_preset=selected)
            return
        if self.timer_running and self.phase == "focus":
            self._save_focus_segment(False)
        self._stop_timer_callbacks()
        self.focus_minutes, self.short_break_minutes, self.long_break_minutes = values
        self.timer_preset = selected
        self._save_setting("timer_preset", selected)
        self._save_setting("focus_minutes", str(values[0]))
        self._save_setting("short_break_minutes", str(values[1]))
        self._save_setting("long_break_minutes", str(values[2]))
        self.db.commit()
        self.plan_blocks = self._default_plan()
        self.timeline_step = 0
        self.phase = self.plan_blocks[0]["phase"]
        self.phase_seconds = self.plan_blocks[0]["seconds"]
        self.remaining = self.phase_seconds
        self.timeline_tick_base = 0.0
        self.timeline_tick_started_at = None
        self._save_plan()
        self._render_timer(force_redraw=True)
        self._pulse_phase_change()

    def _draw_daily_goal(self):
        canvas = self.active_total
        canvas.delete("all")
        width = canvas.winfo_width()
        if width < 40:
            return
        text = (f"{len(self.tracked_apps)} app đang theo dõi"
                if self.tracked_apps else "Chưa chọn app theo dõi")
        canvas.create_text(0, 3, anchor="nw", text=text,
                           font=("Segoe UI", 9), fill=TEXT if self.tracked_apps else MUTED)
        value = self._format_time(self.active_seconds) if self.tracked_apps else "—"
        canvas.create_text(width, 3, anchor="ne", text=value,
                           font=("Segoe UI", 9, "bold"), fill=TEXT)

    def _focus_count_today(self):
        return self.db.execute("SELECT COUNT(*) FROM focus_sessions WHERE day=? AND completed=1",
                               (date.today().isoformat(),)).fetchone()[0]

    def _format_time(self, seconds: int) -> str:
        seconds = max(0, int(seconds))
        return f"{seconds // 3600}h {seconds % 3600 // 60:02}m"

    def _bind_numeric_wheel(self, field, variable, low, high):
        def change(delta):
            try:
                current = int(variable.get())
            except (TypeError, ValueError):
                current = low
            steps = max(1, abs(delta) // 120)
            direction = 1 if delta > 0 else -1
            variable.set(str(min(high, max(low, current + direction * steps))))
            return "break"

        field.bind("<MouseWheel>", lambda event: change(event.delta))
        field.bind("<Button-4>", lambda _event: change(120))
        field.bind("<Button-5>", lambda _event: change(-120))

    def _number_entry(self, parent, variable, low, high, width=5):
        field = tk.Entry(parent, textvariable=variable, width=width,
                         bg=CARD2, fg=TEXT, insertbackground=TEXT,
                         relief="flat", bd=0, justify="center",
                         highlightthickness=0, font=("Segoe UI", 11, "bold"))
        self._bind_numeric_wheel(field, variable, low, high)
        return field

    def _show_add_cycle_menu(self):
        self.add_cycle_menu.tk_popup(self.add_cycle_button.winfo_rootx(),
                                     self.add_cycle_button.winfo_rooty() -
                                     self.add_cycle_menu.winfo_reqheight())
        self.add_cycle_menu.grab_release()

    def _add_plan_blocks(self, phases):
        if len(self.plan_blocks) + len(phases) > 64:
            messagebox.showinfo("Đã đủ chu kỳ", "Timeline tối đa 64 block.")
            return
        self.plan_blocks.extend({"phase": phase, "seconds": self._phase_duration(phase)}
                                for phase in phases)
        self._save_plan()
        if self.timeline_step == len(self.plan_blocks) - len(phases) - 1 and self.remaining <= 0:
            self._activate_plan_block(self.timeline_step + 1)
        else:
            self._render_timer(force_redraw=True)
        self.root.after_idle(lambda: self.timeline_canvas.xview_moveto(1.0))
        self.root.after_idle(self._draw_timeline_scrollbar)

    def _remove_plan_pair(self):
        if len(self.plan_blocks) <= 1:
            return
        new_length = max(1, len(self.plan_blocks) - 2)
        if self.timeline_step >= new_length:
            self._stop_timer_callbacks()
            if self.phase == "focus":
                self._save_focus_segment(False)
            self._activate_plan_block(new_length - 1)
        del self.plan_blocks[new_length:]
        self._save_plan()
        self.timeline_step = min(self.timeline_step, len(self.plan_blocks) - 1)
        self._render_timer(force_redraw=True)

    def _select_plan_block(self, index):
        if index == self.timeline_step:
            return
        was_running = self.timer_running
        self._stop_timer_callbacks()
        if self.phase == "focus":
            self._save_focus_segment(False)
        self._activate_plan_block(index)
        if was_running:
            self._toggle_timer()

    def _timeline_mousewheel_delta(self, direction):
        self.timeline_canvas.xview_scroll(direction, "units")
        self._draw_timeline_scrollbar()
        return "break"

    def _timeline_mousewheel(self, event):
        return self._timeline_mousewheel_delta(-1 if event.delta > 0 else 1)

    def _draw_timeline_scrollbar(self):
        bar = getattr(self, "timeline_scrollbar", None)
        canvas = getattr(self, "timeline_canvas", None)
        if bar is None or canvas is None or not bar.winfo_exists():
            return
        viewport = max(1, canvas.winfo_width())
        content = max(viewport, self.timeline_content_width)
        if content <= viewport + 1:
            bar.delete("all")
            bar.pack_forget()
            self.timeline_scroll_drag_offset = None
            return
        if not bar.winfo_manager():
            bar.pack(fill="x", pady=(3, 0))
            self.root.after_idle(self._draw_timeline_scrollbar)
            return
        track_width = max(1, bar.winfo_width())
        first, last = canvas.xview()
        thumb_width = max(42, track_width * viewport / content)
        left = (track_width - thumb_width) * first / max(0.001, 1 - viewport / content)
        self.timeline_scroll_thumb = (left, left + thumb_width)
        bar.delete("all")
        bar.create_line(3, 5, track_width - 3, 5, fill=STROKE, width=2,
                        capstyle="round", tags=("track",))
        bar.create_line(left + 4, 5, left + thumb_width - 4, 5,
                        fill="#62677f", width=4, capstyle="round", tags=("thumb",))

    def _timeline_scrollbar_press(self, event):
        if not hasattr(self, "timeline_scroll_thumb"):
            self._draw_timeline_scrollbar()
        left, right = getattr(self, "timeline_scroll_thumb", (0, 0))
        if left <= event.x <= right:
            self.timeline_scroll_drag_offset = event.x - left
        else:
            self.timeline_scroll_drag_offset = (right - left) / 2
            self._timeline_scrollbar_drag(event)

    def _timeline_scrollbar_drag(self, event):
        offset = self.timeline_scroll_drag_offset
        if offset is None:
            return
        bar_width = max(1, self.timeline_scrollbar.winfo_width())
        thumb_left = min(max(0, event.x - offset), bar_width - 1)
        viewport = max(1, self.timeline_canvas.winfo_width())
        content = max(viewport, self.timeline_content_width)
        thumb_width = self.timeline_scroll_thumb[1] - self.timeline_scroll_thumb[0]
        fraction = max(0.0, min(1.0, thumb_left / max(1, bar_width - thumb_width)))
        self.timeline_canvas.xview_moveto(fraction)
        self._draw_timeline_scrollbar()

    def _timeline_scrollbar_release(self, _event):
        self.timeline_scroll_drag_offset = None

    def _render_timer(self, force_redraw=False):
        text = ("Tạm dừng" if self.timer_running else
                "Tiếp tục" if self.timeline_tick_base else "Bắt đầu")
        icon = "pause" if self.timer_running else "play"
        self.start_button.config(text=text, image=icon_image(self.root, icon, TEXT, 16))
        self.start_button.icon_name = icon
        finish_at = datetime.fromtimestamp(self._plan_finish_timestamp()).strftime("%H:%M")
        total_seconds = sum(block["seconds"] for block in self.plan_blocks)
        total_minutes = total_seconds // 60
        self.plan_summary.config(
            text=f"{len(self.plan_blocks)} pha · {total_minutes // 60}h {total_minutes % 60:02}m"
                 f"   ·   Dự kiến kết thúc {finish_at}")
        self._draw_timer_bar(force=force_redraw)
        self._draw_timeline(force=force_redraw)

    def _show_eye_hint(self, text):
        self.eye_hint.config(text=text)
        self.eye_hint.pack(fill="x", pady=(8, 0))

    def _current_phase_progress(self) -> float:
        elapsed = self.timeline_tick_base
        if self.timer_running and self.timeline_tick_started_at is not None:
            elapsed += time.monotonic() - self.timeline_tick_started_at
        return min(1.0, max(0.0, elapsed / max(1, self.phase_seconds)))

    def _current_cycle_progress(self) -> float:
        """Return progress within this block, independent of plan length."""
        if self.phase == "eye":
            return self._current_phase_progress()
        duration = self._step_duration(self.timeline_step)
        if duration <= 0:
            return 0.0
        elapsed = self.timeline_tick_base
        if self.timer_running and self.timeline_tick_started_at is not None:
            elapsed += time.monotonic() - self.timeline_tick_started_at
        return min(1.0, max(0.0, elapsed / duration))

    def _animate_gradient_band(self):
        self.timeline_animation_after = None
        if not self.timer_running or not self.gradient_items:
            return
        self._position_gradient_band()
        self.timeline_animation_after = self.root.after(50, self._animate_gradient_band)

    def _position_gradient_band(self):
        if not self.gradient_items or "progress" not in self.timer_items:
            return
        width = max(1, self.timer_canvas.winfo_width())
        # The large bar is local to the active block.  Its denominator comes
        # from that block alone; the full plan length is used only by the
        # lower timeline and its end-time summary.
        cycle_progress = self._current_cycle_progress()
        filled_width = int(width * cycle_progress)
        self.timer_canvas.coords(self.timer_items["progress"],
                                    0, 0, filled_width, 57)
        self.timer_canvas.coords(self.timer_items["progress_line"],
                                    0, 56, filled_width, 56)
        base_rgb = (52, 59, 130) if self.phase == "focus" else (44, 61, 101)
        background_rgb = tuple(int(CARD[i:i + 2], 16) for i in (1, 3, 5))
        # Feather the progress endpoint into the track instead of clipping it
        # sharply when the current phase approaches 100%.
        fade_width = min(72.0, filled_width * 0.18)
        fade_start = max(0.0, filled_width - fade_width)
        if self.edge_fade_items and fade_width > 0:
            step_width = fade_width / len(self.edge_fade_items)
            for index, item in enumerate(self.edge_fade_items):
                blend = (index + 0.5) / len(self.edge_fade_items)
                blend = blend * blend * (3.0 - 2.0 * blend)
                color = "#" + "".join(
                    f"{round(a + (b - a) * blend):02x}"
                    for a, b in zip(base_rgb, background_rgb))
                x1 = fade_start + index * step_width
                x2 = min(filled_width, x1 + step_width + 0.4)
                self.timer_canvas.coords(item, x1, 0, x2, 56)
                self.timer_canvas.itemconfigure(item, fill=color, state="normal")
        else:
            for item in self.edge_fade_items:
                self.timer_canvas.coords(item, -100, 0, -99, 0)
        if not filled_width or not self.timer_running:
            for item in self.gradient_items:
                self.timer_canvas.coords(item, -100, 0, -99, 0)
            return
        peak_rgb = (172, 187, 255) if self.phase == "focus" else (161, 190, 255)
        # Keep the moving highlight long and continuous.  A short clipped
        # band makes its trailing edge look like a hard rectangle; the tail
        # now fades smoothly across a substantial part of the filled phase.
        lead = max(18.0, filled_width * 0.16)
        elapsed = time.monotonic() - (self.gradient_started_at or time.monotonic())
        phase = (elapsed % 3.0) / 3.0 if self.timer_running else 0.0
        tail = max(72.0, filled_width * 0.72)
        travel = filled_width + tail + lead
        head = phase * travel - tail
        slice_width = filled_width / len(self.gradient_items)
        for index, item in enumerate(self.gradient_items):
            x1 = index * slice_width
            x2 = min(filled_width, x1 + slice_width + 0.5)
            center = (x1 + x2) / 2
            distance = head - center
            if distance >= 0:
                # Long exponential tail behind the moving head.
                weight = math.exp(-distance / tail)
            else:
                # Smoothstep on the leading edge, avoiding a visible cutoff.
                lead_progress = max(0.0, min(1.0, 1.0 + distance / lead))
                weight = lead_progress * lead_progress * (3.0 - 2.0 * lead_progress)
            if center > fade_start and fade_width > 0:
                edge_progress = max(0.0, min(1.0,
                    (filled_width - center) / fade_width))
                edge_fade = edge_progress * edge_progress * (3.0 - 2.0 * edge_progress)
                weight *= edge_fade
            color = "#" + "".join(
                f"{round(a + (b - a) * weight):02x}" for a, b in zip(base_rgb, peak_rgb))
            self.timer_canvas.coords(item, x1, 0, x2, 56)
            self.timer_canvas.itemconfigure(item, fill=color, state="normal")

    def _pulse_phase_change(self):
        self.phase_pulse = 0.0
        self._render_timer(force_redraw=True)

    def _phase_for_step(self, step: int) -> str:
        if 0 <= step < len(self.plan_blocks):
            return self.plan_blocks[step]["phase"]
        return self.plan_blocks[-1]["phase"]

    def _draw_timeline(self, force=False):
        canvas = self.timeline_canvas
        width = canvas.winfo_width()
        if width < 80:
            return
        durations = tuple(self._step_duration(i) for i in range(len(self.plan_blocks)))
        key = (width, self.timeline_step, durations)
        if not force and key == self.timeline_key:
            self._update_timeline_values()
            return
        canvas.delete("all")
        self.cycle_segment_items = []
        self.timeline_key = key
        segment_widths = [max(72.0, duration / 60 * 1.35) for duration in durations]
        content_width = max(width, sum(segment_widths))
        self.timeline_content_width = content_width
        self.timeline_segment_widths = segment_widths
        canvas.configure(scrollregion=(0, 0, content_width, 40))

        colors = {"focus": "#292f62", "short": "#252c3d", "long": "#343247"}
        x = 0.0
        for index, duration in enumerate(durations):
            segment = segment_widths[index]
            phase = self._phase_for_step(index)
            active = index == self.timeline_step and self.phase != "eye"
            end = x + segment - 3
            tag = f"phase-{index}"
            box = canvas.create_rectangle(
                x, 2, end, 36, fill=colors[phase],
                outline=GREEN if active else "", width=2 if active else 1, tags=(tag,))
            label = canvas.create_text(
                (x + end) / 2, 19, text="", fill="#ffffff" if active else "#c6c9d8",
                font=("Segoe UI", 9, "bold"), tags=(tag,))
            canvas.tag_bind(tag, "<Enter>", lambda event, i=index: self._hover_phase(event, i))
            canvas.tag_bind(tag, "<Leave>", lambda _event, i=index: self._unhover_phase(i))
            canvas.tag_bind(tag, "<Button-1>", lambda _event, i=index: self._select_plan_block(i))
            self.cycle_segment_items.append((box, label, index, segment))
            x += segment

        self.timeline_items["playhead"] = canvas.create_line(
            0, 0, 0, 39, fill=TEXT, width=2, tags=("timeline-playhead",))
        canvas.tag_raise(self.timeline_items["playhead"])

        self._update_timeline_values()

    def _draw_timer_bar(self, force=False):
        canvas = self.timer_canvas
        width = canvas.winfo_width()
        if width < 80:
            return
        if self.timeline_animation_after:
            self.root.after_cancel(self.timeline_animation_after)
            self.timeline_animation_after = None
        canvas.delete("all")
        self.gradient_items = []
        self.edge_fade_items = []
        base_fill = "#343b82" if self.phase == "focus" else "#2c3d65"
        accent = GREEN if self.phase == "focus" else "#a6adff"
        self.timer_items = {
            "progress": canvas.create_rectangle(0, 0, 0, 57, fill=base_fill, outline=""),
            "progress_line": canvas.create_line(0, 56, 0, 56, fill=accent, width=2),
            "clock": canvas.create_text(width / 2, 27, text="", fill=TEXT,
                                        font=("Consolas", 29, "bold")),
        }
        self.edge_fade_items = [
            canvas.create_rectangle(-100, 0, -99, 56, fill=base_fill, outline="")
            for _ in range(32)]
        canvas.create_line(0, 56, width, 56, fill=STROKE, width=2)
        self.gradient_items = [
            canvas.create_rectangle(-100, 0, -99, 56, fill=base_fill, outline="")
            for _ in range(96)]
        # Canvas items are stacked in creation order; put the countdown above
        # both the progress fill and animated gradient so the bar never masks
        # its digits.
        canvas.tag_raise(self.timer_items["clock"])
        self._position_gradient_band()

    def _update_timeline_values(self):
        if not self.timeline_items:
            return
        canvas = self.timeline_canvas
        progress = self._current_phase_progress()
        remaining = max(0, math.ceil(self.phase_seconds * (1 - progress)))
        self._position_gradient_band()
        current_start = sum(segment for _box, _label, index, segment
                            in self.cycle_segment_items if index < self.timeline_step)
        current_width = next((segment for _box, _label, index, segment
                              in self.cycle_segment_items if index == self.timeline_step), 0)
        playhead_x = current_start + current_width * progress
        canvas.coords(self.timeline_items["playhead"], playhead_x, 0, playhead_x, 39)
        total_seconds = sum(block["seconds"] for block in self.plan_blocks)
        total_minutes = total_seconds // 60
        self.plan_summary.config(
            text=f"{len(self.plan_blocks)} pha · {total_minutes // 60}h {total_minutes % 60:02}m"
                 f"   ·   Dự kiến kết thúc {self._cycle_finish_time()}")
        for _box, label_item, index, segment in self.cycle_segment_items:
            active = index == self.timeline_step and self.phase != "eye"
            duration = self._step_duration(index)
            if active:
                label = (f"{math.ceil(progress * 100)}%" if self.hovered_phase == index
                         else f"{remaining // 60:02}:{remaining % 60:02}")
            else:
                label = f"{max(1, round(duration / 60))}′"
            if not active and segment < 35:
                label = f"{max(1, round(duration / 60))}′"
            canvas.itemconfigure(label_item, text=label,
                                 fill="#ffffff" if active else "#c6c9d8",
                                 state="normal")
            canvas.tag_raise(label_item)
        self._draw_timeline_scrollbar()
        timer_items = self.timer_items
        if "clock" in timer_items:
            timer_canvas = self.timer_canvas
            timer_width = timer_canvas.winfo_width()
            timer_canvas.itemconfigure(timer_items["clock"],
                                       text=f"{remaining // 60:02}:{remaining % 60:02}")
        if self.timer_running:
            if not self.timeline_animation_after and self.gradient_items:
                self.timeline_animation_after = self.root.after(50, self._animate_gradient_band)

    def _show_phase_tip(self, event, step):
        self._hide_phase_tip()
        tip = tk.Toplevel(self.root)
        tip.overrideredirect(True)
        tip.configure(bg=TEXT)
        phase_name = {"focus": "Tập trung", "short": "Nghỉ ngắn", "long": "Nghỉ dài"}[
            self._phase_for_step(step)]
        finish = self._phase_finish_time(step)
        if step == self.timeline_step:
            percent = math.ceil(self._current_phase_progress() * 100)
            text = f"{phase_name} · hoàn thành {percent}% · xong {finish}"
        else:
            text = (f"{phase_name} · xong {finish}" if step > self.timeline_step
                    else f"{phase_name} · đã hoàn thành")
        tk.Label(tip, text=text, bg=TEXT, fg=BG, padx=9, pady=5,
                 font=("Segoe UI", 9)).pack()
        tip.geometry(f"+{event.x_root + 10}+{event.y_root + 12}")
        self.phase_tooltip = tip

    def _hover_phase(self, event, step):
        self.hovered_phase = step
        self._show_phase_tip(event, step)
        self._draw_timeline()

    def _unhover_phase(self, step):
        if self.hovered_phase == step:
            self.hovered_phase = None
            self._hide_phase_tip()
            self._draw_timeline()

    def _hide_phase_tip(self):
        if self.phase_tooltip:
            self.phase_tooltip.destroy()
            self.phase_tooltip = None

    def _open_duration_settings(self, initial_preset=None):
        dialog = tk.Toplevel(self.root)
        shell = self._dialog_shell(dialog, "Thời lượng phiên")
        body = tk.Frame(shell, bg=BG, padx=26, pady=22)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="Thời lượng phiên", bg=BG, fg=TEXT,
                 font=("Segoe UI", 15, "bold")).pack(anchor="w")
        tk.Label(body, text="Chọn nhịp gợi ý hoặc chỉnh từng khoảng thời gian.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(5, 16))
        preset_var = tk.StringVar(value=initial_preset or self.timer_preset)
        tk.Label(body, text="NHỊP GỢI Ý", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(0, 6))
        preset_control = tk.Frame(body, bg=CARD2, padx=12, pady=10, cursor="hand2")
        preset_control.pack(anchor="w", fill="x", pady=(0, 18))
        preset_label = tk.Label(preset_control, textvariable=preset_var, bg=CARD2,
                                fg=TEXT, anchor="w", font=("Segoe UI", 10), cursor="hand2")
        preset_label.pack(side="left", fill="x", expand=True)
        preset_arrow = tk.Label(preset_control, text="⌄", bg=CARD2, fg=MUTED,
                                font=("Segoe UI", 12), cursor="hand2")
        preset_arrow.pack(side="right")
        preset_menu = tk.Menu(dialog, tearoff=0, bg=CARD2, fg=TEXT,
                              activebackground=GREEN, activeforeground="#ffffff",
                              bd=0, borderwidth=0, relief="flat",
                              activeborderwidth=0,
                              font=("Segoe UI", 10))
        fields = tk.Frame(body, bg=BG)
        fields.pack(fill="x")
        entries = []
        for label, value in (("Tập trung", self.focus_minutes),
                             ("Nghỉ ngắn", self.short_break_minutes),
                             ("Nghỉ dài", self.long_break_minutes)):
            row = tk.Frame(fields, bg=CARD, padx=13, pady=9)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=label, bg=CARD, fg=TEXT, anchor="w",
                     font=("Segoe UI", 10)).pack(side="left")
            value_var = tk.StringVar(value=str(value))
            tk.Label(row, text="phút", bg=CARD, fg=MUTED,
                     font=("Segoe UI", 9)).pack(side="right", padx=(0, 9))
            self._number_entry(row, value_var, 1, 240, width=5).pack(
                side="right", ipady=5, padx=(0, 8))
            entries.append(value_var)

        def fill_preset(_event=None):
            preset_values = TIMER_PRESETS.get(preset_var.get())
            if preset_values:
                for field, value in zip(entries, preset_values):
                    field.set(str(value))

        for preset_name in TIMER_PRESETS:
            preset_menu.add_command(
                label=preset_name,
                command=lambda name=preset_name: (
                    preset_var.set(name), fill_preset()))

        def show_preset_menu(_event=None):
            try:
                preset_menu.tk_popup(preset_control.winfo_rootx(),
                                     preset_control.winfo_rooty() + preset_control.winfo_height())
            finally:
                preset_menu.grab_release()

        for widget in (preset_control, preset_label, preset_arrow):
            widget.bind("<Button-1>", show_preset_menu)
        footer = tk.Frame(body, bg=BG)
        footer.pack(fill="x", pady=(20, 0))

        def save():
            try:
                values = [int(item.get()) for item in entries]
                if any(value < 1 or value > 240 for value in values):
                    raise ValueError
            except ValueError:
                messagebox.showwarning("Thời lượng không hợp lệ", "Nhập số phút từ 1 đến 240.", parent=dialog)
                return
            if self.timer_running and self.phase == "focus":
                self._save_focus_segment(False)
            self._stop_timer_callbacks()
            self.focus_minutes, self.short_break_minutes, self.long_break_minutes = values
            named_preset = next((name for name, vals in TIMER_PRESETS.items()
                                 if vals is not None and vals == tuple(values)), None)
            self.timer_preset = named_preset or "Tùy chỉnh"
            self.preset.set(self.timer_preset)
            self._save_setting("focus_minutes", str(values[0]))
            self._save_setting("short_break_minutes", str(values[1]))
            self._save_setting("long_break_minutes", str(values[2]))
            self._save_setting("timer_preset", self.timer_preset)
            self.db.commit()
            selected_values = TIMER_PRESETS.get(preset_var.get())
            if (selected_values is not None and tuple(values) == selected_values
                    and named_preset == preset_var.get()):
                self.plan_blocks = self._default_plan()
                self.timeline_step = 0
            self._refresh_plan_durations()
            self.phase = self._phase_for_step(self.timeline_step)
            self.phase_seconds = self._step_duration(self.timeline_step)
            self.remaining = self.phase_seconds
            self.timeline_tick_base = 0.0
            self.timeline_tick_started_at = None
            self._render_timer(force_redraw=True)
            self._pulse_phase_change()
            dialog.destroy()

        def cancel():
            self.preset.set(self.timer_preset)
            dialog.destroy()

        self._button(footer, "Hủy", cancel).pack(side="right")
        self._button(footer, "Lưu", save, primary=True).pack(side="right", padx=(0, 8))
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dialog.winfo_height()) // 2
        dialog.geometry(f"+{x}+{y}")
        self._show_modal_dialog(dialog)

    def _toggle_timer(self):
        if self.timer_running:
            self.timeline_tick_base = self.phase_seconds * self._current_phase_progress()
            self.timeline_tick_started_at = None
            self.remaining = max(0, math.ceil(self.phase_seconds - self.timeline_tick_base))
            self.timer_running = False
            if self.timer_after:
                self.root.after_cancel(self.timer_after)
                self.timer_after = None
            if self.timeline_animation_after:
                self.root.after_cancel(self.timeline_animation_after)
                self.timeline_animation_after = None
            if self.phase == "focus":
                self._save_focus_segment(False)
            self._render_timer()
            return
        if self.remaining <= 0:
            self.phase_seconds = self._step_duration(self.timeline_step)
            self.remaining = self.phase_seconds
            self.timeline_tick_base = 0.0
        if not self.timeline_tick_base:
            self.eye_hint.pack_forget()
        self.timer_running = True
        self.gradient_started_at = time.monotonic()
        if self.phase == "focus" and self.focus_started is None:
            self.focus_started = datetime.now()
            self.focus_elapsed = 0
            self.eye_reminded = False
        self.timeline_tick_started_at = time.monotonic()
        self.timer_after = self.root.after(1000, self._timer_tick)
        self._render_timer()

    def _timer_tick(self):
        if not self.timer_running:
            return
        # Arm the next tick before painting. A drawing error must not silently
        # cancel the timer loop and leave the clock frozen until another click.
        self.timer_after = self.root.after(1000, self._timer_tick)
        self.remaining -= 1
        self.timeline_tick_base = self.phase_seconds - self.remaining
        self.timeline_tick_started_at = time.monotonic()
        if self.phase == "focus":
            self.focus_elapsed += 1
            if self.focus_elapsed >= 20 * 60 and self.focus_elapsed % (20 * 60) == 0:
                self._show_eye_hint("Đến lúc nghỉ mắt · nhìn xa khoảng 6 m trong 20 giây.")
                self.root.bell()
            if self.focus_elapsed >= 20 * 60 and self.focus_elapsed < 20 * 60 + 2:
                self.eye_reminded = True
        if self.remaining <= 0:
            if self.timer_after:
                self.root.after_cancel(self.timer_after)
                self.timer_after = None
            self.timeline_tick_base = float(self.phase_seconds)
            self.timeline_tick_started_at = None
            self._complete_phase()
            return
        self._render_timer()

    def _save_focus_segment(self, completed: bool):
        elapsed = max(0, self.focus_elapsed)
        if elapsed >= 60 and self.focus_started:
            self.db.execute("INSERT INTO focus_sessions(started,day,seconds,completed) VALUES(?,?,?,?)",
                            (self.focus_started.isoformat(timespec="seconds"),
                             self.focus_started.date().isoformat(), elapsed, int(completed)))
            self.db.commit()
        self.focus_started = None
        self.focus_elapsed = 0

    def _complete_phase(self):
        old = self.phase
        if self.timer_after:
            self.root.after_cancel(self.timer_after)
            self.timer_after = None
        if old == "focus":
            self._save_focus_segment(True)
            self.focus_count_today = self._focus_count_today()
        self.eye_hint.pack_forget()
        self.root.bell()
        if old == "eye" and self.eye_resume_state:
            (self.timeline_step, self.phase, self.phase_seconds,
             self.remaining, self.timeline_tick_base) = self.eye_resume_state
            self.eye_resume_state = None
            self.timeline_tick_started_at = None
            self.timer_running = False
            self._render_timer(force_redraw=True)
            self._toggle_timer()
            return
        next_step = self.timeline_step + 1
        if next_step >= len(self.plan_blocks):
            self.timer_running = False
            if self.timeline_animation_after:
                self.root.after_cancel(self.timeline_animation_after)
                self.timeline_animation_after = None
            self.remaining = 0
            self.timeline_tick_base = float(self.phase_seconds)
            self.timeline_tick_started_at = None
            self._show_eye_hint(
                f"Đã hoàn tất timeline lúc {datetime.now().strftime('%H:%M')}.")
            self._render_timer(force_redraw=True)
        else:
            self.timer_running = False
            self._activate_plan_block(next_step)
            self._toggle_timer()
        self._refresh_dashboard()

    def _reset_timer(self):
        self.timer_running = False
        if self.phase == "focus":
            self._save_focus_segment(False)
        self.eye_hint.pack_forget()
        self.remaining = self.phase_seconds
        self.timeline_tick_base = 0.0
        self.timeline_tick_started_at = None
        if self.timer_after:
            self.root.after_cancel(self.timer_after)
            self.timer_after = None
        if self.timeline_animation_after:
            self.root.after_cancel(self.timeline_animation_after)
            self.timeline_animation_after = None
        self._render_timer()
        self._refresh_dashboard()

    def _skip_phase(self):
        self._select_plan_block(min(self.timeline_step + 1, len(self.plan_blocks) - 1))

    def _start_eye_break(self):
        if self.phase != "eye":
            elapsed = self.phase_seconds * self._current_phase_progress()
            self.eye_resume_state = (
                self.timeline_step, self.phase, self.phase_seconds,
                max(0, math.ceil(self.phase_seconds - elapsed)), elapsed)
            if self.phase == "focus" and self.timer_running:
                self._save_focus_segment(False)
        self._stop_timer_callbacks()
        self.phase = "eye"
        self.phase_seconds = 20
        self.remaining = 20
        self.timeline_tick_base = 0.0
        self.timeline_tick_started_at = None
        self.eye_hint.pack_forget()
        self._render_timer()
        self._pulse_phase_change()
        self._toggle_timer()

    def _previous_phase(self):
        self._select_plan_block(max(0, self.timeline_step - 1))

    def _stop_timer_callbacks(self):
        self.timer_running = False
        if self.timer_after:
            self.root.after_cancel(self.timer_after)
            self.timer_after = None
        if self.timeline_animation_after:
            self.root.after_cancel(self.timeline_animation_after)
            self.timeline_animation_after = None

    def _select_target_app(self):
        candidate = self.last_foreground_app
        if not candidate:
            messagebox.showinfo("Chưa nhận diện được app",
                                "Mở app muốn theo dõi khoảng 5 giây, rồi quay lại Clocktime.")
            return False
        if candidate in self.tracked_apps:
            messagebox.showinfo("App đã có", f"{candidate} đã nằm trong danh sách theo dõi.")
            return False
        if not messagebox.askyesno("Thêm app theo dõi", f"Theo dõi thời gian sử dụng {candidate}?"):
            return False
        self.tracked_apps.append(candidate)
        self._save_tracked_apps()
        self.last_sample = time.monotonic()
        self._refresh_dashboard()
        return True

    def _toggle_tracking(self):
        if not self.tracked_apps:
            messagebox.showinfo("Chưa có app theo dõi", "Bấm + rồi thêm app đang mở trước.")
            return
        self.tracking = not self.tracking
        self.last_sample = time.monotonic()
        self._refresh_dashboard()

    def _tracker_tick(self):
        now = time.monotonic()
        elapsed = min(15, max(0, round(now - self.last_sample)))
        self.last_sample = now
        app = get_foreground_app()
        old_app = self.current_foreground_app
        self.current_foreground_app = app
        if app:
            self.last_foreground_app = app
        targets = {name.casefold() for name in self.tracked_apps}
        old_selected = bool(self.tracking and old_app and old_app.casefold() in targets)
        current_selected = bool(self.tracking and app and app.casefold() in targets)
        activity_recorded = (current_selected and elapsed and idle_seconds() < 75)
        if activity_recorded:
            self.db.execute("""INSERT INTO target_activity(day,app,seconds) VALUES(?,?,?)
                    ON CONFLICT(day,app) DO UPDATE SET seconds=seconds+excluded.seconds""",
                            (date.today().isoformat(), app, elapsed))
            self.db.commit()
        chips_changed = (old_selected != current_selected
                         or (old_selected and current_selected and old_app != app))
        minute_key = datetime.now().strftime("%Y-%m-%d %H:%M")
        redraw_heatmap = bool(activity_recorded and minute_key != self.last_heatmap_refresh_minute)
        if redraw_heatmap:
            self.last_heatmap_refresh_minute = minute_key
        if activity_recorded or chips_changed:
            self._refresh_dashboard(redraw_heatmap=redraw_heatmap,
                                    rebuild_app_chips=chips_changed)
        self.tracker_after = self.root.after(5000, self._tracker_tick)

    def _active_for_day(self, day: str) -> int:
        if not self.tracked_apps:
            return 0
        marks = ",".join("?" for _ in self.tracked_apps)
        return self.db.execute(
            f"SELECT COALESCE(SUM(seconds),0) FROM target_activity WHERE day=? AND app IN ({marks})",
            (day, *self.tracked_apps),
        ).fetchone()[0]

    def _refresh_dashboard(self, redraw_heatmap=True, rebuild_app_chips=True):
        today = date.today().isoformat()
        self.active_seconds = self._active_for_day(today)
        focus = self.db.execute("SELECT COALESCE(SUM(seconds),0) FROM focus_sessions WHERE day=?",
                                (today,)).fetchone()[0]
        self.focus_total.config(text=self._format_time(focus))
        self.tracker_button.config(
            text="",
            image=icon_image(self.root, "eye" if self.tracking else "target",
                             "#ffffff" if self.tracking else MUTED, 16),
            bg=GREEN if self.tracking else CARD,
            fg="#ffffff" if self.tracking else TEXT,
            activebackground="#7f8aff" if self.tracking else CARD2,
            activeforeground="#ffffff" if self.tracking else TEXT)
        self.tracker_button.icon_name = "eye" if self.tracking else "target"
        self.tracker_button.tooltip_text = (
            "Theo dõi app đang bật · bấm để tắt" if self.tracking
            else "Theo dõi app đang tắt · bấm để bật")
        if rebuild_app_chips:
            for child in self.tracked_apps_frame.winfo_children():
                child.destroy()
            for app_name in self.tracked_apps:
                is_current = bool(self.tracking and self.current_foreground_app
                                  and app_name.casefold() == self.current_foreground_app.casefold())
                row_bg = "#272a42" if is_current else CARD
                app_row = tk.Frame(
                    self.tracked_apps_frame, bg=row_bg, padx=8, pady=2,
                    highlightthickness=1 if is_current else 0,
                    highlightbackground="#6976f5" if is_current else CARD)
                app_row.pack(fill="x", pady=3)
                tk.Label(app_row, text="●" if is_current else "·", bg=row_bg,
                         fg="#9ba5ff" if is_current else MUTED,
                         font=("Segoe UI", 9 if is_current else 12, "bold")).pack(
                             side="left", padx=(0, 8))
                tk.Label(app_row, text=app_name, bg=row_bg,
                         fg="#ffffff" if is_current else TEXT,
                         font=("Segoe UI", 9, "bold" if is_current else "normal")).pack(
                             side="left", fill="x", expand=True)
                if is_current:
                    tk.Label(app_row, text="ĐANG DÙNG", bg=row_bg, fg="#aeb6ff",
                             font=("Segoe UI", 7, "bold")).pack(side="right", padx=(5, 2))
                remove = tk.Button(app_row, text="×",
                                   command=lambda name=app_name: self._remove_tracked_app(name),
                                   bg=row_bg, fg=MUTED, activebackground=CARD2,
                                   activeforeground=TEXT, relief="flat", bd=0,
                                   padx=5, pady=0, cursor="hand2",
                                   highlightthickness=0, font=("Segoe UI", 11))
                remove.pack(side="left", padx=(5, 0))
                remove.tooltip_text = f"Bỏ {app_name} khỏi danh sách"
                remove.bind("<Enter>", lambda _event, b=remove: self._schedule_tooltip(b))
                remove.bind("<Leave>", lambda _event: self._hide_tooltip())
        self._draw_daily_goal()
        if redraw_heatmap:
            self._draw_heatmap()

    def _remove_tracked_app(self, app_name):
        self.tracked_apps = [name for name in self.tracked_apps if name.casefold() != app_name.casefold()]
        if not self.tracked_apps:
            self.tracking = False
        self._save_tracked_apps()
        self._refresh_dashboard()

    def _set_heat_range(self, value: str):
        if value not in ("1 tuần", "1 tháng", "3 tháng"):
            return
        self.heat_range = value
        for label, button in self.range_buttons.items():
            selected = label == value
            button.configure(bg="#33354a" if selected else CARD2,
                             fg=TEXT if selected else MUTED,
                             activebackground="#3d4059" if selected else "#303034",
                             activeforeground=TEXT,
                             highlightthickness=1 if selected else 0,
                             highlightbackground=GREEN if selected else CARD2)
        height = {"1 tuần": 108, "1 tháng": 320, "3 tháng": 210}[value]
        self.heat_canvas.configure(height=height)
        self._draw_heatmap()

    @staticmethod
    def _month_label(year: int, month: int):
        names = ("", "Tháng Một", "Tháng Hai", "Tháng Ba", "Tháng Tư", "Tháng Năm",
                 "Tháng Sáu", "Tháng Bảy", "Tháng Tám", "Tháng Chín",
                 "Tháng Mười", "Tháng Mười Một", "Tháng Mười Hai")
        return f"{names[month]} {year}"

    def _day_level(self, day: date, totals):
        minutes = totals.get(day.isoformat(), 0) // 60
        return 0 if minutes == 0 else 1 if minutes < 30 else 2 if minutes < 120 else 3 if minutes < 240 else 4

    def _draw_month_grid(self, canvas, year, month, x, y, width, compact=False):
        title_height = 26 if compact else 34
        header_height = 21 if compact else 25
        row_height = 22 if compact else 37
        row_gap = 4 if compact else 5
        pad = 5 if compact else 8
        grid_width = width - 2 * pad
        if not compact:
            slot = min(104, grid_width / 7)
            grid_width = slot * 7
            x += (width - grid_width) / 2
        # Calendar columns always start Monday and retain six fixed week rows.
        canvas.create_text(x + width / 2, y + title_height / 2,
                           text=self._month_label(year, month), fill=TEXT,
                           font=("Segoe UI", 10 if compact else 12, "bold"))
        weekdays = ("T2", "T3", "T4", "T5", "T6", "T7", "CN")
        slot = grid_width / 7
        for col, label in enumerate(weekdays):
            canvas.create_text(x + pad + (col + 0.5) * slot, y + title_height + header_height / 2,
                               text=label, fill=MUTED,
                               font=("Segoe UI", 7 if compact else 8, "bold"))

        first_weekday, _days_in_month = calendar_module.monthrange(year, month)
        grid_start = date(year, month, 1) - timedelta(days=first_weekday)
        today = date.today()
        for row in range(6):
            for col in range(7):
                day = grid_start + timedelta(days=row * 7 + col)
                left = x + pad + col * slot + (3 if compact else 5)
                top = y + title_height + header_height + row * (row_height + row_gap)
                right = x + pad + (col + 1) * slot - (3 if compact else 5)
                bottom = top + row_height
                in_month = day.month == month
                # Neighboring dates remain visible in their real weekday slots.
                if not in_month:
                    canvas.create_text((left + right) / 2, (top + bottom) / 2,
                                       text=str(day.day), fill="#555761",
                                       font=("Segoe UI", 8 if compact else 9))
                    continue
                level = self._day_level(day, self.activity_totals)
                fill = GREEN_LEVELS[level]
                outline = GREEN if day == today else ""
                canvas.create_rectangle(left, top, right, bottom, fill=fill,
                                        outline=outline, width=2 if day == today else 0,
                                        tags=(f"d{day.isoformat()}",))
                text_color = "#ffffff" if day == today or level >= 3 else TEXT if level else MUTED
                canvas.create_text((left + right) / 2, (top + bottom) / 2,
                                   text=str(day.day), fill=text_color,
                                   font=("Segoe UI", 8 if compact else 9,
                                         "bold" if day == today else "normal"),
                                   tags=(f"d{day.isoformat()}",))
                canvas.tag_bind(f"d{day.isoformat()}", "<Enter>",
                                lambda _e, d=day: self._show_day_tip(
                                    d, self.activity_totals.get(d.isoformat(), 0) // 60))

    def _draw_heatmap(self):
        if not hasattr(self, "heat_canvas"):
            return
        canvas = self.heat_canvas
        canvas.delete("all")
        today = date.today()
        if self.heat_range == "1 tuần":
            start = today - timedelta(days=today.weekday())
            end = start + timedelta(days=6)
        elif self.heat_range == "1 tháng":
            start = today.replace(day=1)
            end = today.replace(day=calendar_module.monthrange(today.year, today.month)[1])
        else:
            first_month = today.month - 2
            start_year = today.year + (first_month - 1) // 12
            start_month = (first_month - 1) % 12 + 1
            start = date(start_year, start_month, 1)
            end = today.replace(day=calendar_module.monthrange(today.year, today.month)[1])

        self.activity_totals = {}
        if self.tracked_apps:
            marks = ",".join("?" for _ in self.tracked_apps)
            self.activity_totals = {day: seconds for day, seconds in self.db.execute(
                "SELECT day, SUM(seconds) FROM target_activity "
                f"WHERE day BETWEEN ? AND ? AND app IN ({marks}) GROUP BY day",
                (start.isoformat(), end.isoformat(), *self.tracked_apps),
            ).fetchall()}

        width = max(280, canvas.winfo_width())
        if self.heat_range == "1 tuần":
            slot = (width - 16) / 7
            labels = ("T2", "T3", "T4", "T5", "T6", "T7", "CN")
            for col in range(7):
                day = start + timedelta(days=col)
                x1 = 8 + col * slot
                canvas.create_text(x1 + slot / 2, 15,
                                   text=f"{labels[col]}  {day.day}", fill=TEXT if day == today else MUTED,
                                   font=("Segoe UI", 9, "bold" if day == today else "normal"))
                y1, y2 = 33, 76
                level = self._day_level(day, self.activity_totals)
                canvas.create_rectangle(x1 + 4, y1, x1 + slot - 4, y2,
                                        fill=GREEN_LEVELS[level],
                                        outline=GREEN if day == today else "",
                                        width=2 if day == today else 0,
                                        tags=(f"d{day.isoformat()}",))
                canvas.create_text(x1 + slot / 2, (y1 + y2) / 2, text=self._format_time(
                    self.activity_totals.get(day.isoformat(), 0)),
                    fill=TEXT if day == today or level else MUTED,
                    font=("Segoe UI", 9, "bold" if day == today else "normal"),
                    tags=(f"d{day.isoformat()}",))
                canvas.tag_bind(f"d{day.isoformat()}", "<Enter>",
                                lambda _e, d=day: self._show_day_tip(
                                    d, self.activity_totals.get(d.isoformat(), 0) // 60))
        elif self.heat_range == "1 tháng":
            self._draw_month_grid(canvas, today.year, today.month, 8, 2, width - 16)
        else:
            month_width = (width - 40) / 3
            for offset in range(2, -1, -1):
                month_zero = today.year * 12 + today.month - 1 - offset
                year, month_zero = divmod(month_zero, 12)
                month = month_zero + 1
                x = 8 + (2 - offset) * (month_width + 12)
                self._draw_month_grid(canvas, year, month, x, 4, month_width, compact=True)

        total = sum(self.activity_totals.values())
        if self.tracked_apps:
            self.range_summary = f"{self._format_time(total)}  ·  {len(self.tracked_apps)} app"
        else:
            self.range_summary = f"{self.heat_range}  ·  Chưa chọn app theo dõi"
        self.range_label.config(text=self.range_summary)

    def _show_day_tip(self, day: date, minutes: int):
        # Keep it simple and native: show the day and activity in the footer.
        self.range_label.config(text=f"{day.strftime('%d/%m/%Y')}: {self._format_time(minutes * 60)} hoạt động")

    def _export_csv(self):
        path = filedialog.asksaveasfilename(title="Xuất nhật ký hoạt động", defaultextension=".csv",
                                            filetypes=(("CSV", "*.csv"),),
                                            initialfile="focus-activity.csv")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(("Ngày", "App mục tiêu", "Thời gian sử dụng app (giây)"))
            writer.writerows(self.db.execute(
                "SELECT day,app,seconds FROM target_activity ORDER BY day,app"))
            writer.writerow(())
            writer.writerow(("Phiên focus",))
            writer.writerow(("Bắt đầu", "Ngày", "Thời lượng giây", "Hoàn tất"))
            writer.writerows(self.db.execute("SELECT started,day,seconds,completed FROM focus_sessions ORDER BY started"))
        messagebox.showinfo("Đã xuất", f"Đã lưu nhật ký tại:\n{path}")

    def _clear_data(self):
        if messagebox.askyesno("Xóa dữ liệu", "Xóa toàn bộ lịch sử hoạt động và phiên focus trên máy này?"):
            self.db.execute("DELETE FROM activity")
            self.db.execute("DELETE FROM target_activity")
            self.db.execute("DELETE FROM focus_sessions")
            self.db.execute("DELETE FROM settings")
            self.db.commit()
            self.tracking = False
            self.tracked_apps = []
            self._refresh_dashboard()

    def _close(self):
        self._hide_tooltip()
        self.tracking = False
        self.timer_running = False
        if self.timer_after:
            self.root.after_cancel(self.timer_after)
        if self.phase_pulse_after:
            self.root.after_cancel(self.phase_pulse_after)
        if self.tracker_after:
            self.root.after_cancel(self.tracker_after)
        if self.clock_after:
            self.root.after_cancel(self.clock_after)
        self.db.close()
        self.root.destroy()


if __name__ == "__main__":
    if sys.platform != "win32":
        print("Theo dõi app đang dùng hiện cần Windows.")
    app_root = tk.Tk()
    app = FocusApp(app_root)
    app_root.mainloop()
