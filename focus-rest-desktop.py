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
from queue import Empty, SimpleQueue
from tkinter import filedialog, ttk

APP_NAME = "Focus & Nghi mat"
INSTANCE_MUTEX_NAME = "Local\\charcoaleat.Clocktime.SingleInstance"
INSTANCE_EVENT_NAME = "Local\\charcoaleat.Clocktime.ShowExisting"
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
BREAK_SOUNDS = {
    "gentle": ("Nhẹ", "SystemAsterisk"),
    "notice": ("Thông báo", "SystemNotification"),
    "chime": ("Chuông", "SystemExclamation"),
    "question": ("Trong", "SystemQuestion"),
    "alert": ("Rõ", "SystemHand"),
}


def acquire_single_instance():
    """Keep one Clocktime process and ask the existing one to show itself."""
    if sys.platform != "win32":
        return None, None, True
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateEventW.argtypes = (
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p)
    kernel32.CreateEventW.restype = ctypes.c_void_p
    kernel32.OpenEventW.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_wchar_p)
    kernel32.OpenEventW.restype = ctypes.c_void_p
    kernel32.SetEvent.argtypes = (ctypes.c_void_p,)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)

    mutex = kernel32.CreateMutexW(None, False, INSTANCE_MUTEX_NAME)
    if not mutex:
        # If Windows cannot create the mutex, do not prevent the app from opening.
        return None, None, True
    already_running = kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    if already_running:
        show_event = kernel32.OpenEventW(0x0002, False, INSTANCE_EVENT_NAME)
        if show_event:
            kernel32.SetEvent(show_event)
            kernel32.CloseHandle(show_event)
        kernel32.CloseHandle(mutex)
        return None, None, False
    show_event = kernel32.CreateEventW(None, False, False, INSTANCE_EVENT_NAME)
    return mutex, show_event, True


def icon_directory():
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return root / "icons" if getattr(sys, "frozen", False) else root / "assets" / "icons" / "png"


def icon_image(master, name: str, color: str = TEXT, size: int = 18):
    """Load an official icon asset, rasterized from its original SVG."""
    tone = ICON_TONES.get(color, "light")
    size = min(ICON_SIZE_OPTIONS, key=lambda item: abs(item - size))
    key = (name, tone, size)
    if key not in _ICON_IMAGES:
        filename = f"{ICON_NAMES[name]}-{tone}-{size}.png"
        _ICON_IMAGES[key] = tk.PhotoImage(master=master, file=str(icon_directory() / filename))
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
    def _preset_display_text(self, preset_name, values=None):
        values = TIMER_PRESETS.get(preset_name) if values is None else values
        if values is None:
            values = (self.focus_minutes, self.short_break_minutes,
                      self.long_break_minutes)
        base_name = preset_name.split(" · ", 1)[0]
        return f"{base_name} · {values[0]} / {values[1]} / {values[2]}"

    def _preset_display_labels(self):
        return {
            name: ("Tùy chỉnh" if values is None
                   else self._preset_display_text(name, values))
            for name, values in TIMER_PRESETS.items()
        }

    def _read_int_setting(self, key: str, default: int, low: int, high: int) -> int:
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        try:
            return min(high, max(low, int(row[0]))) if row else default
        except (TypeError, ValueError):
            return default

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
        except (AttributeError, OSError):
            pass

    def _dialog_shell(self, dialog, title, parent=None):
        parent = parent or self.root
        dialog.title(title)
        dialog.overrideredirect(True)
        dialog.configure(bg=BG)
        dialog.resizable(False, False)
        dialog.transient(parent)
        shell = tk.Frame(dialog, bg=BG, highlightthickness=1,
                         highlightbackground=GREEN)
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

    def _show_modal_dialog(self, dialog, parent=None):
        parent = parent or self.root
        # Map and raise custom borderless dialogs before grabbing input. Grabbing
        # an unmapped Toplevel can make the owner feel frozen on some Windows
        # builds if the dialog is not raised above its owner first.
        dialog.deiconify()
        dialog.lift(parent)
        dialog.attributes("-topmost", True)
        dialog.focus_force()
        dialog.grab_set()

        def settle_dialog_stack():
            if not dialog.winfo_exists():
                return
            # Do not raise the dialog above its borderless dropdown. Wait
            # until the popup has fully closed before settling window order.
            if self.preset_popup is not None:
                dialog.after(100, settle_dialog_stack)
                return
            dialog.attributes("-topmost", False)
            # Borderless transient windows can otherwise fall behind an
            # overrideredirect owner after the temporary topmost lift.
            dialog.lift(parent)
            dialog.focus_force()

        dialog.after(180, settle_dialog_stack)

    def _message_dialog(self, title, message, kind="info", confirm=False, parent=None):
        parent = parent or self.root
        previous_grab = self.root.grab_current()
        result = {"value": False}
        dialog = tk.Toplevel(parent)
        dialog.withdraw()
        shell = self._dialog_shell(dialog, title, parent=parent)
        body = tk.Frame(shell, bg=BG, padx=24, pady=20)
        body.pack(fill="both", expand=True)
        content = tk.Frame(body, bg=BG)
        content.pack(fill="x")
        accent = "#f1b65c" if kind == "warning" else GREEN
        symbol = "!" if kind == "warning" else "?" if confirm else "i"
        badge = tk.Canvas(content, width=38, height=38, bg=BG,
                          highlightthickness=0, bd=0)
        badge.pack(side="left", anchor="n", padx=(0, 14))
        badge.create_oval(2, 2, 36, 36, fill=accent, outline="")
        badge.create_text(19, 19, text=symbol, fill="#ffffff",
                          font=("Segoe UI", 13, "bold"))
        tk.Label(content, text=message, bg=BG, fg=TEXT, justify="left",
                 anchor="w", wraplength=380,
                 font=("Segoe UI", 10)).pack(side="left", fill="x", expand=True,
                                              pady=(7, 0))
        actions = tk.Frame(body, bg=BG)
        actions.pack(fill="x", pady=(20, 0))

        def finish(value=False):
            result["value"] = value
            if dialog.winfo_exists():
                dialog.destroy()

        if confirm:
            self._button(actions, "Hủy", lambda: finish(False)).pack(side="right")
            self._button(actions, "Đồng ý", lambda: finish(True), primary=True).pack(
                side="right", padx=(0, 8))
        else:
            self._button(actions, "Đã hiểu", lambda: finish(True), primary=True).pack(
                side="right")
        dialog.bind("<Escape>", lambda _event: finish(False))
        dialog.bind("<Return>", lambda _event: finish(True))
        dialog.update_idletasks()
        width = max(420, dialog.winfo_reqwidth())
        height = dialog.winfo_reqheight()
        x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
        dialog.geometry(f"{width}x{height}+{x}+{y}")
        self._show_modal_dialog(dialog, parent=parent)
        dialog.wait_window()
        if previous_grab is not None and previous_grab.winfo_exists():
            previous_grab.grab_set()
        return result["value"]

    def _notify(self, title, message, kind="info", parent=None):
        self._message_dialog(title, message, kind=kind, parent=parent)

    def _confirm(self, title, message, parent=None):
        return self._message_dialog(title, message, confirm=True, parent=parent)

    def __init__(self, root: tk.Tk, instance_mutex=None, instance_event=None):
        self.root = root
        self.instance_mutex = instance_mutex
        self.instance_event = instance_event
        self.instance_event_after = None
        self.root.withdraw()
        self.root.title("Clocktime")
        self.app_icon = tk.PhotoImage(master=self.root,
                                      file=str(icon_directory() / "clocktime-app.png"))
        self.root.iconphoto(True, self.app_icon)
        self.root.overrideredirect(True)
        self.root.geometry("1180x886+100+80")
        self.root.minsize(960, 826)
        self.root.configure(bg=BG)
        self.window_maximized = False
        self.restore_geometry = None
        self.drag_offset = None
        self.tray_icon = None
        self.tray_ready = False
        self.tray_after = None
        self.hidden_to_tray = False
        self.tray_base_image = None
        self.tray_badge_minutes = None
        self.tray_events = SimpleQueue()
        self.preset_popup = None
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
        saved_tracking = self._read_string_setting(
            "tracking_enabled", "1" if self.tracked_apps else "0")
        self.tracking = bool(self.tracked_apps and saved_tracking == "1")
        self._save_setting("tracking_enabled", "1" if self.tracking else "0")
        self.app_focus_mode = bool(
            self.tracked_apps
            and self.tracking
            and self._read_string_setting("app_focus_mode", "0") == "1")
        self._save_setting("app_focus_mode", "1" if self.app_focus_mode else "0")
        self.db.commit()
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
        self.break_overlay_opacity = self._read_int_setting(
            "break_overlay_opacity", 80, 20, 100)
        legacy_sound_enabled = self._read_string_setting("break_sound_enabled", "1")
        legacy_sound_name = self._read_string_setting("break_sound_name", "gentle")
        self.break_start_sound_enabled = self._read_string_setting(
            "break_start_sound_enabled", legacy_sound_enabled) == "1"
        self.break_start_sound_name = self._read_string_setting(
            "break_start_sound_name", legacy_sound_name)
        if self.break_start_sound_name not in BREAK_SOUNDS:
            self.break_start_sound_name = "gentle"
        self.break_end_sound_enabled = self._read_string_setting(
            "break_end_sound_enabled", "1") == "1"
        self.break_end_sound_name = self._read_string_setting(
            "break_end_sound_name", "chime")
        if self.break_end_sound_name not in BREAK_SOUNDS:
            self.break_end_sound_name = "chime"
        self.break_overlay_size = self._read_string_setting(
            "break_overlay_size", "large")
        if self.break_overlay_size not in ("compact", "large", "fullscreen"):
            self.break_overlay_size = "large"
        self._save_setting("break_overlay_opacity", str(self.break_overlay_opacity))
        self._save_setting(
            "break_start_sound_enabled", "1" if self.break_start_sound_enabled else "0")
        self._save_setting("break_start_sound_name", self.break_start_sound_name)
        self._save_setting(
            "break_end_sound_enabled", "1" if self.break_end_sound_enabled else "0")
        self._save_setting("break_end_sound_name", self.break_end_sound_name)
        self._save_setting("break_overlay_size", self.break_overlay_size)
        self.db.commit()
        self.phase_seconds = self._phase_duration(self.phase)
        self.plan_blocks = self._load_plan()
        self.timeline_step = 0
        self.phase = self.plan_blocks[0]["phase"]
        self.phase_seconds = self.plan_blocks[0]["seconds"]
        self.eye_resume_state = None
        self.clock_after = None
        self.hovered_phase = None
        self.timer_bar_hovered = False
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
        self.app_focus_gate_after = None
        self.app_focus_waiting = False
        self.break_overlay = None
        self.break_overlay_clock = None
        self.break_overlay_after = None
        self.recording_app = None
        self.app_clock_after = None
        self.app_clock_labels = {}
        self.app_daily_totals = {}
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
        self._app_focus_gate_tick()
        self.root.protocol("WM_DELETE_WINDOW", self._hide_to_tray)
        self.root.bind("<Map>", self._restore_borderless_window, add="+")
        self._set_taskbar_style()
        self.root.deiconify()
        self._start_tray()
        self._poll_instance_event()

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
        tip.configure(bg=GREEN)
        tk.Label(tip, text=widget.tooltip_text, bg=CARD2, fg=TEXT,
                 font=("Segoe UI", 9), padx=8, pady=4).pack(padx=1, pady=1)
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
        tk.Button(controls, text="×", command=self._hide_to_tray,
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
        self.preset_display = tk.StringVar(
            value=f"{self._preset_display_text(self.timer_preset)}   ▾")
        self.preset.trace_add("write", lambda *_: self.preset_display.set(
            f"{self._preset_display_text(self.preset.get())}   ▾"))
        self.preset_button = tk.Button(
            setup_row, textvariable=self.preset_display, command=self._show_preset_menu,
            anchor="w", width=34, padx=12, pady=8,
            bg=CARD2, fg=TEXT, activebackground="#30313d", activeforeground=TEXT,
            relief="flat", bd=0, highlightthickness=1,
            highlightbackground=STROKE, highlightcolor=GREEN,
            cursor="hand2", font=("Segoe UI", 9, "bold"))
        self.preset_button.pack(side="left", padx=(0, 8))
        self.break_settings_button = self._button(
            setup_row, "", self._open_break_settings, icon="eye")
        self.break_settings_button.config(padx=10, pady=8, highlightbackground=STROKE)
        self.break_settings_button.tooltip_text = "Cài đặt màn hình nghỉ"
        self.break_settings_button.pack(side="left")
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
        self.timer_canvas.bind("<Enter>", lambda _event: self._set_timer_bar_hovered(True))
        self.timer_canvas.bind("<Leave>", lambda _event: self._set_timer_bar_hovered(False))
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
        summary_row = tk.Frame(timer, bg=CARD)
        summary_row.pack(fill="x", pady=(2, 0))
        self.finish_summary = tk.Label(summary_row, text="", bg=CARD, fg=MUTED,
                                       anchor="w", font=("Segoe UI", 9))
        self.finish_summary.pack(side="left")
        self.plan_summary = tk.Label(summary_row, text="", bg=CARD, fg=MUTED,
                                     anchor="e", font=("Segoe UI", 9))
        self.plan_summary.pack(side="right")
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
        self.target_button = self._button(usage_head, "", self._select_target_app, icon="plus")
        self.target_button.pack(side="right")
        for button in (self.target_button,):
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
        tracking_controls = tk.Frame(dashboard, bg=CARD)
        tracking_controls.pack(fill="x", pady=(12, 2))
        tracking_controls.columnconfigure(0, weight=1, uniform="tracking-actions")
        tracking_controls.columnconfigure(1, weight=1, uniform="tracking-actions")
        self.tracker_button = self._button(
            tracking_controls, "Theo dõi app", self._toggle_tracking,
            icon="target")
        self.tracker_button.config(
            padx=10, pady=9, anchor="center", bg=CARD2,
            activebackground="#30313d", highlightthickness=1,
            highlightbackground=STROKE, font=("Segoe UI", 9, "bold"))
        self.tracker_button.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.app_focus_button = self._button(
            tracking_controls, "Chỉ tính khi dùng app", self._toggle_app_focus_mode,
            icon="clock")
        self.app_focus_button.config(
            padx=9, pady=9, anchor="center", bg=CARD2,
            activebackground="#30313d", highlightthickness=1,
            highlightbackground=STROKE, font=("Segoe UI", 9, "bold"))
        self.app_focus_button.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self.tracked_apps_frame = tk.Frame(dashboard, bg=CARD)
        self.tracked_apps_frame.pack(fill="x", pady=(8, 0))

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
        heat_level_tips = (
            "Không hoạt động · 0 phút",
            "Ít · 1–29 phút",
            "Vừa · 30 phút–1 giờ 59 phút",
            "Nhiều · 2 giờ–3 giờ 59 phút",
            "Rất nhiều · từ 4 giờ trở lên",
        )
        for shade, tip_text in zip(GREEN_LEVELS, heat_level_tips):
            mark = tk.Canvas(legend, width=11, height=11, bg=CARD, highlightthickness=0)
            mark.pack(side="left", padx=1)
            mark.create_rectangle(1, 1, 10, 10, fill=shade, outline="")
            mark.tooltip_text = tip_text
            mark.bind("<Enter>", lambda _event, item=mark: self._schedule_tooltip(item))
            mark.bind("<Leave>", lambda _event: self._hide_tooltip())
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
            self.root.after_idle(self._restore_window_style)

    def _restore_window_style(self):
        if self.root.state() == "normal":
            self.root.overrideredirect(True)
            self._set_taskbar_style()

    def _set_taskbar_style(self):
        if sys.platform != "win32":
            return
        # Tk gives its borderless wrapper WS_EX_TOOLWINDOW by default.
        # Switch the wrapper (not the Tk child HWND) to WS_EX_APPWINDOW.
        self.root.update_idletasks()
        user32 = ctypes.windll.user32
        frame_id = self.root.wm_frame()
        hwnd = ctypes.c_void_p(int(frame_id, 0) if isinstance(frame_id, str)
                              else int(frame_id))
        get_style = user32.GetWindowLongW
        get_style.argtypes = (ctypes.c_void_p, ctypes.c_int)
        get_style.restype = ctypes.c_long
        set_style = user32.SetWindowLongW
        set_style.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_long)
        set_style.restype = ctypes.c_long
        style = get_style(hwnd, -20)  # GWL_EXSTYLE
        app_style = (style & ~0x80) | 0x40000
        if style != app_style:
            set_style(hwnd, -20, app_style)

    def _start_tray(self):
        if sys.platform != "win32":
            return
        try:
            import pystray
            from PIL import Image

            with Image.open(icon_directory() / "clocktime-app.png") as source:
                self.tray_base_image = source.convert("RGBA")
            minutes = max(0, math.ceil(self.remaining / 60))
            image = self._build_tray_badge(minutes)
            self.tray_badge_minutes = minutes
            events = self.tray_events
            menu = pystray.Menu(
                pystray.MenuItem("Mở Clocktime",
                                 lambda _icon, _item: events.put("open"), default=True),
                pystray.MenuItem("Thoát",
                                 lambda _icon, _item: events.put("exit")),
            )
            self.tray_icon = pystray.Icon(
                "Clocktime", image, f"Clocktime · còn {minutes} phút", menu)
            def tray_setup(icon):
                icon.visible = False
                events.put("ready")

            self.tray_icon.run_detached(setup=tray_setup)
            self.tray_after = self.root.after(150, self._poll_tray)
        except (ImportError, OSError):
            self.tray_icon = None

    def _build_tray_badge(self, minutes):
        from PIL import Image, ImageDraw, ImageFont

        image = self.tray_base_image.copy()
        # At notification-area size a corner badge is too small to read. Dim
        # the logo and use the whole icon as a high-contrast minute display.
        shade = Image.new("RGBA", image.size, (10, 11, 18, 165))
        image = Image.alpha_composite(image, shade)
        draw = ImageDraw.Draw(image)
        text = str(minutes) if minutes < 100 else "99+"
        font_size = 48 if len(text) == 1 else 38 if len(text) == 2 else 25
        try:
            font = ImageFont.truetype("segoeuib.ttf", font_size)
        except OSError:
            font = ImageFont.load_default(size=font_size)
        left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
        text_width, text_height = right - left, bottom - top
        x = (image.width - text_width) / 2 - left
        y = (image.height - text_height) / 2 - top - 1
        draw.text((x, y), text, font=font, fill=(255, 255, 255, 255),
                  stroke_width=2, stroke_fill=(45, 52, 118, 255))
        return image

    def _update_tray_badge(self):
        if self.tray_icon is None or self.tray_base_image is None:
            return
        minutes = max(0, math.ceil(self.remaining / 60))
        if minutes == self.tray_badge_minutes:
            return
        self.tray_badge_minutes = minutes
        self.tray_icon.icon = self._build_tray_badge(minutes)
        self.tray_icon.title = f"Clocktime · còn {minutes} phút"

    def _poll_tray(self):
        self.tray_after = None
        while True:
            try:
                action = self.tray_events.get_nowait()
            except Empty:
                break
            if action == "ready":
                self.tray_ready = True
                self.tray_icon.visible = self.hidden_to_tray
            elif action == "open":
                self._show_from_tray()
            elif action == "exit":
                self._close()
                return
        self.tray_after = self.root.after(150, self._poll_tray)

    def _hide_to_tray(self):
        self.hidden_to_tray = True
        if not self.tray_ready:
            if self.tray_icon is None:
                self._close()
            else:
                self.root.withdraw()
            return
        try:
            self.tray_icon.visible = True
        except (OSError, ValueError):
            self._minimize_window()
            return
        self._hide_tooltip()
        self._hide_phase_tip()
        self.root.withdraw()

    def _show_from_tray(self):
        self.hidden_to_tray = False
        # Remove the notification-area icon before mapping the main window so
        # Windows never shows Clocktime in both places at once.
        if self.tray_icon is not None:
            try:
                self.tray_icon.visible = False
            except (OSError, ValueError):
                pass
        self.root.overrideredirect(True)
        self._set_taskbar_style()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _poll_instance_event(self):
        self.instance_event_after = None
        if sys.platform == "win32" and self.instance_event:
            kernel32 = ctypes.windll.kernel32
            kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
            kernel32.WaitForSingleObject.restype = ctypes.c_ulong
            if kernel32.WaitForSingleObject(self.instance_event, 0) == 0:
                self._show_from_tray()
        self.instance_event_after = self.root.after(250, self._poll_instance_event)

    def _show_preset_menu(self):
        self._open_preset_popup(
            self.preset_button, self.preset.get(), self._choose_preset,
            labels=self._preset_display_labels())

    def _open_preset_popup(self, anchor, selected, choose, options=None, labels=None):
        if self.preset_popup is not None:
            return
        values = list(options or TIMER_PRESETS)
        labels = labels or {}
        previous_focus = anchor.focus_get()
        owner = anchor.winfo_toplevel()
        popup = tk.Toplevel(owner, bg=GREEN)
        self.preset_popup = popup
        popup.withdraw()
        popup.overrideredirect(True)
        popup.transient(owner)
        rows = []
        closing = {"value": False}

        def dismiss(value=None):
            if self.preset_popup is not popup or closing["value"]:
                return "break"
            closing["value"] = True
            self.preset_popup = None
            if popup.winfo_exists():
                popup.destroy()
            if previous_focus is not None and previous_focus.winfo_viewable():
                previous_focus.focus_set()
            if value is not None:
                # Let Tk finish the popup click/destroy event before a preset
                # callback updates fields or opens another modal dialog.
                anchor.after_idle(lambda selected=value: choose(selected))
            return "break"

        for value in values:
            row = tk.Button(popup, text=labels.get(value, value), anchor="w", padx=12, pady=6,
                            bg="#343858" if value == selected else CARD2,
                            fg=TEXT, activebackground="#3b4069", activeforeground=TEXT,
                            bd=0, relief="flat", overrelief="flat", highlightthickness=0,
                            font=("Segoe UI", 10), cursor="hand2",
                            command=lambda name=value: dismiss(name))
            row.pack(fill="x", padx=1)
            rows.append(row)
            row.bind("<Return>", lambda _event, name=value: dismiss(name))
            row.bind("<FocusIn>", lambda _event, item=row: item.config(relief="sunken"))
            row.bind("<FocusOut>", lambda _event, item=row: item.config(relief="flat"))
        rows[0].pack_configure(pady=(1, 0))
        rows[-1].pack_configure(pady=(0, 1))

        def move_focus(event):
            index = rows.index(event.widget) if event.widget in rows else 0
            rows[(index + (1 if event.keysym == "Down" else -1)) % len(rows)].focus_set()
            return "break"

        def outside_click(event):
            hit = popup.winfo_containing(event.x_root, event.y_root)
            if hit is None or hit.winfo_toplevel() is not popup:
                return dismiss()

        def on_destroy(event):
            if event.widget is popup and self.preset_popup is popup:
                self.preset_popup = None

        def check_focus():
            if self.preset_popup is popup and popup.focus_displayof() not in rows:
                dismiss()

        popup.bind("<Destroy>", on_destroy)
        popup.bind("<FocusOut>", lambda _event: popup.after_idle(check_focus))
        popup.bind("<ButtonPress-1>", outside_click)
        popup.bind("<Escape>", lambda _event: dismiss())
        popup.bind("<Up>", move_focus)
        popup.bind("<Down>", move_focus)
        popup.update_idletasks()
        width = max(anchor.winfo_width(), popup.winfo_reqwidth())
        height = popup.winfo_reqheight()
        x = anchor.winfo_rootx()
        y = anchor.winfo_rooty() + anchor.winfo_height() + 3
        if y + height > anchor.winfo_screenheight() and anchor.winfo_rooty() >= height + 3:
            y = anchor.winfo_rooty() - height - 3
        popup.geometry(f"{width}x{height}+{x}+{y}")
        popup.deiconify()
        popup.lift(owner)
        rows[values.index(selected) if selected in values else 0].focus_force()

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
        hours, remainder = divmod(seconds, 3600)
        minutes = remainder // 60
        return f"{hours}h {minutes:02}m" if hours else f"{minutes}m"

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

    def _add_plan_blocks(self, phases):
        if len(self.plan_blocks) + len(phases) > 64:
            self._notify("Đã đủ chu kỳ", "Timeline tối đa 64 block.")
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
        was_running = self.timer_running or self.app_focus_waiting
        self._dismiss_break_overlay()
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
        text = ("Chờ app" if self.app_focus_waiting else
                "Tạm dừng" if self.timer_running else
                "Tiếp tục" if self.timeline_tick_base else "Bắt đầu")
        icon = "pause" if self.timer_running else "play"
        self.start_button.config(text=text, image=icon_image(self.root, icon, TEXT, 16))
        self.start_button.icon_name = icon
        finish_at = datetime.fromtimestamp(self._plan_finish_timestamp()).strftime("%H:%M")
        total_seconds = sum(block["seconds"] for block in self.plan_blocks)
        total_minutes = total_seconds // 60
        self.plan_summary.config(
            text=f"{len(self.plan_blocks)} pha · {total_minutes // 60}h {total_minutes % 60:02}m")
        self.finish_summary.config(text=f"Kết thúc {finish_at}")
        self._update_tray_badge()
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
        return self._current_phase_progress()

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
        loop = (elapsed % 3.6) / 3.6 if self.timer_running else 0.0
        tail = max(72.0, filled_width * 0.72)
        # The highlight keeps travelling behind the progress fill. The filled
        # portion is only a mask: the head continues beyond its right edge.
        # Periodic copies overlap outside the mask, so wrapping at the left
        # edge is continuous rather than stopping and fading at the endpoint.
        period = filled_width + tail + lead
        head = -lead + loop * period
        slice_width = filled_width / len(self.gradient_items)
        for index, item in enumerate(self.gradient_items):
            x1 = index * slice_width
            x2 = min(filled_width, x1 + slice_width + 0.5)
            center = (x1 + x2) / 2
            weights = []
            for band_head in (head - period, head, head + period):
                distance = band_head - center
                if distance >= 0:
                    # Long exponential tail behind the moving head.
                    band_weight = math.exp(-distance / tail)
                else:
                    # Smoothstep on the leading edge, avoiding a visible cutoff.
                    lead_progress = max(0.0, min(1.0, 1.0 + distance / lead))
                    band_weight = lead_progress * lead_progress * (3.0 - 2.0 * lead_progress)
                weights.append(band_weight)
            weight = max(weights)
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
            canvas.tag_bind(
                tag, "<Double-Button-1>",
                lambda _event, i=index: self._select_plan_block(i))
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
            text=f"{len(self.plan_blocks)} pha · {total_minutes // 60}h {total_minutes % 60:02}m")
        self.finish_summary.config(
            text=f"Kết thúc {self._cycle_finish_time()}")
        self._update_tray_badge()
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
            clock_text = (f"{math.ceil(progress * 100)}%" if self.timer_bar_hovered
                          else f"{remaining // 60:02}:{remaining % 60:02}")
            timer_canvas.itemconfigure(timer_items["clock"],
                                       text=clock_text)
        if self.timer_running:
            if not self.timeline_animation_after and self.gradient_items:
                self.timeline_animation_after = self.root.after(50, self._animate_gradient_band)

    def _show_phase_tip(self, event, step):
        self._hide_phase_tip()
        tip = tk.Toplevel(self.root)
        tip.overrideredirect(True)
        tip.configure(bg=GREEN)
        phase_name = {"focus": "Tập trung", "short": "Nghỉ ngắn", "long": "Nghỉ dài"}[
            self._phase_for_step(step)]
        finish = self._phase_finish_time(step)
        if step == self.timeline_step:
            percent = math.ceil(self._current_phase_progress() * 100)
            text = f"{phase_name} · hoàn thành {percent}% · xong {finish}"
        else:
            text = (f"{phase_name} · xong {finish}" if step > self.timeline_step
                    else f"{phase_name} · đã hoàn thành")
        tk.Label(tip, text=text, bg=CARD2, fg=TEXT, padx=9, pady=5,
                 font=("Segoe UI", 9)).pack(padx=1, pady=1)
        tip.geometry(f"+{event.x_root + 10}+{event.y_root + 12}")
        self.phase_tooltip = tip

    def _set_timer_bar_hovered(self, hovered):
        self.timer_bar_hovered = bool(hovered)
        self._update_timeline_values()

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

    def _open_break_settings(self):
        dialog = tk.Toplevel(self.root)
        shell = self._dialog_shell(dialog, "Màn hình nghỉ")
        body = tk.Frame(shell, bg=BG, padx=28, pady=22)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="Màn hình nghỉ", bg=BG, fg=TEXT,
                 font=("Segoe UI", 16, "bold")).pack(anchor="w")
        tk.Label(body, text="Gọn, vừa đủ để nhắc bạn rời màn hình.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(
                     anchor="w", pady=(5, 18))

        opacity_var = tk.StringVar(value=str(self.break_overlay_opacity))
        size_var = tk.StringVar(value=self.break_overlay_size)
        appearance = tk.Frame(
            body, bg=CARD, padx=16, pady=14,
            highlightthickness=1, highlightbackground=STROKE)
        appearance.pack(fill="x")
        tk.Label(appearance, text="Hiển thị", bg=CARD, fg=TEXT,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w")
        opacity_row = tk.Frame(appearance, bg=CARD)
        opacity_row.pack(fill="x", pady=(12, 10))
        tk.Label(opacity_row, text="Độ hiển thị", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left")
        tk.Label(opacity_row, text="%", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="right", padx=(0, 6))
        opacity_entry = self._number_entry(
            opacity_row, opacity_var, 20, 100, width=4)
        opacity_entry.config(bg="#292a35", font=("Segoe UI", 10, "bold"))
        opacity_entry.pack(side="right", ipady=4, padx=(0, 6))
        tk.Frame(appearance, bg=STROKE, height=1).pack(fill="x", pady=(0, 11))
        tk.Label(appearance, text="Kích thước cửa sổ", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 7))
        size_row = tk.Frame(appearance, bg=CARD)
        size_row.pack(fill="x")
        size_buttons = {}

        def choose_size(value):
            size_var.set(value)
            for key, button in size_buttons.items():
                selected = key == value
                button.config(
                    bg="#343858" if selected else CARD2,
                    fg="#ffffff" if selected else MUTED,
                    activebackground="#414776",
                    highlightthickness=1 if selected else 0,
                    highlightbackground=GREEN)

        for value, label in (("compact", "Gọn"), ("large", "Lớn"),
                             ("fullscreen", "Toàn màn hình")):
            button = tk.Button(
                size_row, text=label, command=lambda item=value: choose_size(item),
                relief="flat", bd=0, padx=12, pady=7, cursor="hand2",
                bg=CARD2, fg=MUTED, activeforeground="#ffffff",
                highlightthickness=0, font=("Segoe UI", 9, "bold"))
            button.pack(side="left", fill="x", expand=True,
                        padx=(0, 5) if value != "fullscreen" else 0)
            size_buttons[value] = button
        choose_size(size_var.get())

        sound_labels = {key: value[0] for key, value in BREAK_SOUNDS.items()}

        def build_sound_card(title, description, enabled_default, sound_default, stage):
            enabled_var = tk.BooleanVar(value=enabled_default)
            sound_var = tk.StringVar(value=sound_default)
            display_var = tk.StringVar(
                value=f"{sound_labels.get(sound_default, 'Nhẹ')}    ⌄")
            card = tk.Frame(
                body, bg=CARD, padx=16, pady=13,
                highlightthickness=1, highlightbackground=STROKE)
            card.pack(fill="x", pady=(10, 0))
            head = tk.Frame(card, bg=CARD)
            head.pack(fill="x")
            copy = tk.Frame(head, bg=CARD)
            copy.pack(side="left", fill="x", expand=True)
            tk.Label(copy, text=title, bg=CARD, fg=TEXT,
                     font=("Segoe UI", 10, "bold")).pack(anchor="w")
            tk.Label(copy, text=description, bg=CARD, fg=MUTED,
                     font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 0))
            toggle = tk.Button(
                head, relief="flat", bd=0, padx=10, pady=4, cursor="hand2",
                activeforeground=TEXT, highlightthickness=0,
                font=("Segoe UI", 9, "bold"))
            toggle.pack(side="right", padx=(12, 0))

            def render_toggle():
                enabled = enabled_var.get()
                toggle.config(
                    text="●  Bật" if enabled else "○  Tắt",
                    bg="#30334a" if enabled else CARD2,
                    fg="#aeb6ff" if enabled else MUTED,
                    activebackground="#3a3e5c")

            def toggle_enabled():
                enabled_var.set(not enabled_var.get())
                render_toggle()

            toggle.config(command=toggle_enabled)
            render_toggle()
            controls = tk.Frame(card, bg=CARD)
            controls.pack(fill="x", pady=(11, 0))

            def choose_sound(value):
                sound_var.set(value)
                display_var.set(f"{sound_labels.get(value, value)}    ⌄")

            select = tk.Button(
                controls, textvariable=display_var, anchor="w",
                command=lambda: self._open_preset_popup(
                    select, sound_var.get(), choose_sound,
                    options=BREAK_SOUNDS, labels=sound_labels),
                relief="flat", bd=0, padx=12, pady=8, cursor="hand2",
                bg=CARD2, fg=TEXT, activebackground="#30313d",
                activeforeground=TEXT, highlightthickness=0,
                font=("Segoe UI", 9, "bold"))
            select.pack(side="left", fill="x", expand=True)
            preview = self._button(
                controls, "", lambda: self._play_break_sound(
                    stage, sound_var.get(), force=True), icon="play")
            preview.config(padx=11, pady=8, bg=CARD2, highlightthickness=0)
            preview.tooltip_text = f"Nghe thử âm {title.lower()}"
            preview.pack(side="right", padx=(7, 0))
            return enabled_var, sound_var

        start_sound_enabled, start_sound_var = build_sound_card(
            "Bắt đầu nghỉ", "Phát ngay khi cửa sổ nghỉ xuất hiện.",
            self.break_start_sound_enabled, self.break_start_sound_name, "start")
        end_sound_enabled, end_sound_var = build_sound_card(
            "Kết thúc nghỉ", "Phát khi đồng hồ nghỉ chạy hết.",
            self.break_end_sound_enabled, self.break_end_sound_name, "end")

        footer = tk.Frame(body, bg=BG)
        footer.pack(fill="x", pady=(18, 0))

        def save():
            try:
                opacity = int(opacity_var.get())
                if opacity < 20 or opacity > 100:
                    raise ValueError
            except ValueError:
                self._notify("Độ hiển thị không hợp lệ",
                             "Nhập giá trị từ 20 đến 100%.",
                             kind="warning", parent=dialog)
                return
            self.break_overlay_opacity = opacity
            self.break_start_sound_enabled = start_sound_enabled.get()
            self.break_start_sound_name = start_sound_var.get()
            self.break_end_sound_enabled = end_sound_enabled.get()
            self.break_end_sound_name = end_sound_var.get()
            self.break_overlay_size = size_var.get()
            self._save_setting("break_overlay_opacity", str(opacity))
            self._save_setting(
                "break_start_sound_enabled",
                "1" if self.break_start_sound_enabled else "0")
            self._save_setting("break_start_sound_name", self.break_start_sound_name)
            self._save_setting(
                "break_end_sound_enabled",
                "1" if self.break_end_sound_enabled else "0")
            self._save_setting("break_end_sound_name", self.break_end_sound_name)
            self._save_setting("break_overlay_size", self.break_overlay_size)
            self.db.commit()
            if self.break_overlay is not None and self.break_overlay.winfo_exists():
                self._apply_break_overlay_geometry(self.break_overlay)
            dialog.destroy()

        self._button(footer, "Hủy", dialog.destroy).pack(side="right")
        self._button(footer, "Lưu", save, primary=True).pack(
            side="right", padx=(0, 8))
        dialog.update_idletasks()
        width = max(500, dialog.winfo_reqwidth())
        height = dialog.winfo_reqheight()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2
        dialog.geometry(f"{width}x{height}+{x}+{y}")
        self._show_modal_dialog(dialog)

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
        preset_display_var = tk.StringVar(
            value=self._preset_display_text(preset_var.get()))
        tk.Label(body, text="NHỊP GỢI Ý", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(0, 6))
        preset_control = tk.Frame(body, bg=CARD2, padx=12, pady=10, cursor="hand2")
        preset_control.pack(anchor="w", fill="x", pady=(0, 18))
        preset_label = tk.Label(preset_control, textvariable=preset_display_var, bg=CARD2,
                                fg=TEXT, anchor="w", font=("Segoe UI", 10), cursor="hand2")
        preset_label.pack(side="left", fill="x", expand=True)
        preset_arrow = tk.Label(preset_control, text="⌄", bg=CARD2, fg=MUTED,
                                font=("Segoe UI", 12), cursor="hand2")
        preset_arrow.pack(side="right")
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

        def fill_preset(name):
            preset_var.set(name)
            preset_values = TIMER_PRESETS.get(name)
            preset_display_var.set(self._preset_display_text(name, preset_values))
            if preset_values:
                for field, value in zip(entries, preset_values):
                    field.set(str(value))

        def show_preset_menu(_event=None):
            self._open_preset_popup(
                preset_control, preset_var.get(), fill_preset,
                labels=self._preset_display_labels())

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
                self._notify("Thời lượng không hợp lệ",
                             "Nhập số phút từ 1 đến 240.", kind="warning", parent=dialog)
                return
            if self.timer_running and self.phase == "focus":
                self._save_focus_segment(False)
            self._stop_timer_callbacks()
            self.focus_minutes, self.short_break_minutes, self.long_break_minutes = values
            named_preset = next((name for name, vals in TIMER_PRESETS.items()
                                 if vals is not None and vals == tuple(values)), None)
            self.timer_preset = named_preset or "Tùy chỉnh"
            self.preset.set(self.timer_preset)
            self.preset_display.set(
                f"{self._preset_display_text(self.timer_preset)}   ▾")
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
        if self.app_focus_waiting:
            self.app_focus_waiting = False
            if self.phase == "focus":
                self._save_focus_segment(False)
            self._render_timer()
            return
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
        if (self.phase == "focus" and self.app_focus_mode
                and not self._tracked_app_is_active()):
            self.app_focus_waiting = True
            self._render_timer()
            return
        self.timer_running = True
        self.gradient_started_at = time.monotonic()
        if self.phase == "focus" and self.focus_started is None:
            self.focus_started = datetime.now()
            self.focus_elapsed = 0
            self.eye_reminded = False
        self.timeline_tick_started_at = time.monotonic()
        self.timer_after = self.root.after(1000, self._timer_tick)
        if self.phase in ("short", "long", "eye") and not self.timeline_tick_base:
            self._show_break_overlay()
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

    def _complete_phase(self, play_break_end=True):
        old = self.phase
        if self.timer_after:
            self.root.after_cancel(self.timer_after)
            self.timer_after = None
        if old == "focus":
            self._save_focus_segment(True)
            self.focus_count_today = self._focus_count_today()
        elif old in ("short", "long", "eye") and play_break_end:
            self._play_break_sound("end")
        self.eye_hint.pack_forget()
        self._dismiss_break_overlay()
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
        self.app_focus_waiting = False
        self._dismiss_break_overlay()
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
        self._dismiss_break_overlay()
        if self.timeline_step >= len(self.plan_blocks) - 1:
            self.remaining = 0
            self.timeline_tick_base = float(self.phase_seconds)
            self.timeline_tick_started_at = None
            self._complete_phase(play_break_end=False)
            return
        self._select_plan_block(self.timeline_step + 1)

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
        self.app_focus_waiting = False
        if self.timer_after:
            self.root.after_cancel(self.timer_after)
            self.timer_after = None
        if self.timeline_animation_after:
            self.root.after_cancel(self.timeline_animation_after)
            self.timeline_animation_after = None

    def _tracked_app_is_active(self):
        if not self.tracking or not self.tracked_apps:
            return False
        app = get_foreground_app()
        if not app or idle_seconds() >= 75:
            return False
        targets = {name.casefold() for name in self.tracked_apps}
        return app.casefold() in targets

    def _pause_for_app_focus(self):
        if self.phase != "focus" or not self.timer_running:
            return
        self.timeline_tick_base = self.phase_seconds * self._current_phase_progress()
        self.remaining = max(0, math.ceil(self.phase_seconds - self.timeline_tick_base))
        self.timeline_tick_started_at = None
        self.timer_running = False
        self.app_focus_waiting = True
        if self.timer_after:
            self.root.after_cancel(self.timer_after)
            self.timer_after = None
        if self.timeline_animation_after:
            self.root.after_cancel(self.timeline_animation_after)
            self.timeline_animation_after = None
        self._render_timer()

    def _app_focus_gate_tick(self):
        self.app_focus_gate_after = None
        active = self._tracked_app_is_active() if self.app_focus_mode else False
        if self.app_focus_mode and self.phase == "focus":
            if self.timer_running and not active:
                self._pause_for_app_focus()
            elif self.app_focus_waiting and active:
                self.app_focus_waiting = False
                self._toggle_timer()
        self.app_focus_gate_after = self.root.after(650, self._app_focus_gate_tick)

    def _toggle_app_focus_mode(self):
        if not self.tracking:
            self._notify("Theo dõi app đang tắt",
                         "Bật Theo dõi app trước, rồi mới chọn Chỉ tính khi dùng app.")
            return
        if not self.app_focus_mode and not self.tracked_apps:
            self._notify("Chưa có app tập trung",
                         "Bấm + để thêm ít nhất một app trước khi bật chế độ này.")
            return
        self.app_focus_mode = not self.app_focus_mode
        if self.app_focus_mode:
            if self.phase == "focus" and self.timer_running and not self._tracked_app_is_active():
                self._pause_for_app_focus()
        elif self.app_focus_waiting:
            self.app_focus_waiting = False
            self._toggle_timer()
        self._save_setting("app_focus_mode", "1" if self.app_focus_mode else "0")
        self.db.commit()
        self.last_sample = time.monotonic()
        self._refresh_dashboard()

    def _apply_break_overlay_geometry(self, overlay):
        opacity = min(1.0, max(0.2, self.break_overlay_opacity / 100))
        overlay.attributes("-alpha", opacity)
        screen_width = overlay.winfo_screenwidth()
        screen_height = overlay.winfo_screenheight()
        if self.break_overlay_size == "fullscreen":
            overlay.attributes("-fullscreen", True)
            return
        overlay.attributes("-fullscreen", False)
        width_ratio, height_ratio = (
            (0.64, 0.62) if self.break_overlay_size == "compact" else (0.82, 0.80))
        width = min(screen_width - 40, max(720, int(screen_width * width_ratio)))
        height = min(screen_height - 40, max(500, int(screen_height * height_ratio)))
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2)
        overlay.geometry(f"{width}x{height}+{x}+{y}")

    def _play_break_sound(self, stage="start", sound_name=None, force=False):
        is_end = stage == "end"
        enabled = (self.break_end_sound_enabled if is_end
                   else self.break_start_sound_enabled)
        if not enabled and not force:
            return
        selected = self.break_end_sound_name if is_end else self.break_start_sound_name
        sound_name = sound_name if sound_name in BREAK_SOUNDS else selected
        alias = BREAK_SOUNDS.get(sound_name, BREAK_SOUNDS["gentle"])[1]
        try:
            import winsound
            winsound.PlaySound(
                alias, winsound.SND_ALIAS | winsound.SND_ASYNC)
        except Exception:
            try:
                self.root.bell()
            except tk.TclError:
                pass

    def _show_break_overlay(self):
        if self.phase not in ("short", "long", "eye"):
            return
        if self.break_overlay is not None and self.break_overlay.winfo_exists():
            self.break_overlay.lift()
            return
        overlay = tk.Toplevel(self.root)
        self.break_overlay = overlay
        overlay.withdraw()
        overlay.overrideredirect(True)
        overlay.configure(bg=BG)
        overlay.attributes("-topmost", True)
        self._apply_break_overlay_geometry(overlay)

        glow = tk.Frame(overlay, bg=GREEN, padx=1, pady=1)
        glow.place(relx=0.5, rely=0.5, anchor="center")
        card = tk.Frame(glow, bg=CARD, padx=68, pady=52)
        card.pack()
        phase_title = {
            "short": "Đến giờ nghỉ ngắn",
            "long": "Đến giờ nghỉ dài",
            "eye": "Đến giờ nghỉ mắt",
        }[self.phase]
        tk.Label(card, text=phase_title.upper(), bg=CARD, fg="#aeb6ff",
                 font=("Segoe UI", 11, "bold")).pack()
        tk.Label(card, text="Thả lỏng một chút.", bg=CARD, fg=TEXT,
                 font=("Segoe UI", 28, "bold")).pack(pady=(15, 7))
        tk.Label(card, text="Rời màn hình, thả lỏng vai và nhìn ra xa.",
                 bg=CARD, fg=MUTED, font=("Segoe UI", 12)).pack()
        self.break_overlay_clock = tk.Label(
            card, text="", bg=CARD, fg="#ffffff", font=("Consolas", 58, "bold"))
        self.break_overlay_clock.pack(pady=(28, 30))
        actions = tk.Frame(card, bg=CARD)
        actions.pack()
        self._button(actions, "Ẩn cửa sổ", self._dismiss_break_overlay).pack(
            side="left", padx=(0, 10))
        self._button(actions, "Bỏ qua nghỉ", self._skip_break_from_overlay,
                     primary=True).pack(side="left")
        extend_row = tk.Frame(card, bg=CARD)
        extend_row.pack(pady=(18, 0))
        tk.Label(extend_row, text="Nghỉ thêm", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 8))
        for label, seconds in (("+30 giây", 30), ("+1 phút", 60), ("+3 phút", 180)):
            button = self._button(
                extend_row, label, lambda amount=seconds: self._extend_break(amount))
            button.config(padx=10, pady=5, font=("Segoe UI", 9, "bold"))
            button.pack(side="left", padx=3)
        overlay.bind("<Escape>", lambda _event: self._dismiss_break_overlay())
        overlay.protocol("WM_DELETE_WINDOW", self._dismiss_break_overlay)
        overlay.deiconify()
        overlay.lift()
        overlay.focus_force()
        self._play_break_sound("start")
        self._update_break_overlay()

    def _update_break_overlay(self):
        self.break_overlay_after = None
        overlay = self.break_overlay
        if (overlay is None or not overlay.winfo_exists()
                or self.phase not in ("short", "long", "eye")):
            self._dismiss_break_overlay()
            return
        remaining = max(0, math.ceil(
            self.phase_seconds * (1 - self._current_phase_progress())))
        if self.break_overlay_clock is not None:
            self.break_overlay_clock.config(
                text=f"{remaining // 60:02}:{remaining % 60:02}")
        self.break_overlay_after = self.root.after(250, self._update_break_overlay)

    def _extend_break(self, seconds):
        if self.phase not in ("short", "long", "eye") or seconds <= 0:
            return
        elapsed = self.phase_seconds * self._current_phase_progress()
        self.phase_seconds += int(seconds)
        self.timeline_tick_base = elapsed
        self.timeline_tick_started_at = time.monotonic() if self.timer_running else None
        self.remaining = max(0, math.ceil(self.phase_seconds - elapsed))
        self._render_timer(force_redraw=True)
        if self.break_overlay_clock is not None:
            self.break_overlay_clock.config(
                text=f"{self.remaining // 60:02}:{self.remaining % 60:02}")

    def _dismiss_break_overlay(self):
        if self.break_overlay_after is not None:
            try:
                self.root.after_cancel(self.break_overlay_after)
            except tk.TclError:
                pass
            self.break_overlay_after = None
        overlay = self.break_overlay
        self.break_overlay = None
        self.break_overlay_clock = None
        if overlay is not None:
            try:
                if overlay.winfo_exists():
                    overlay.destroy()
            except tk.TclError:
                pass

    def _skip_break_from_overlay(self):
        self._dismiss_break_overlay()
        self._skip_phase()

    def _select_target_app(self):
        candidate = self.last_foreground_app
        if not candidate:
            self._notify("Chưa nhận diện được app",
                         "Mở app muốn theo dõi khoảng 5 giây, rồi quay lại Clocktime.")
            return False
        if candidate in self.tracked_apps:
            self._notify("App đã có", f"{candidate} đã nằm trong danh sách theo dõi.")
            return False
        if not self._confirm("Thêm app theo dõi",
                             f"Theo dõi thời gian sử dụng {candidate}?"):
            return False
        self.tracked_apps.append(candidate)
        self._save_tracked_apps()
        self.last_sample = time.monotonic()
        self._refresh_dashboard()
        return True

    def _toggle_tracking(self):
        if not self.tracked_apps:
            self._notify("Chưa có app theo dõi", "Bấm + rồi thêm app đang mở trước.")
            return
        self.tracking = not self.tracking
        if not self.tracking:
            self.recording_app = None
            if self.app_focus_mode:
                self.app_focus_mode = False
                self._save_setting("app_focus_mode", "0")
                if self.app_focus_waiting:
                    self.app_focus_waiting = False
                    self._toggle_timer()
        self._save_setting("tracking_enabled", "1" if self.tracking else "0")
        self.db.commit()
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
        previous_recording_app = self.recording_app
        is_actively_used = bool(current_selected and idle_seconds() < 75)
        self.recording_app = app if is_actively_used else None
        activity_recorded = bool(is_actively_used and elapsed)
        if activity_recorded:
            self.db.execute("""INSERT INTO target_activity(day,app,seconds) VALUES(?,?,?)
                    ON CONFLICT(day,app) DO UPDATE SET seconds=seconds+excluded.seconds""",
                            (date.today().isoformat(), app, elapsed))
            self.db.commit()
        recording_changed = ((previous_recording_app or "").casefold()
                             != (self.recording_app or "").casefold())
        chips_changed = (old_selected != current_selected
                         or (old_selected and current_selected and old_app != app)
                         or recording_changed)
        minute_key = datetime.now().strftime("%Y-%m-%d %H:%M")
        redraw_heatmap = bool(activity_recorded and minute_key != self.last_heatmap_refresh_minute)
        if redraw_heatmap:
            self.last_heatmap_refresh_minute = minute_key
        if activity_recorded or chips_changed:
            self._refresh_dashboard(redraw_heatmap=redraw_heatmap,
                                    rebuild_app_chips=chips_changed)
        self.tracker_after = self.root.after(5000, self._tracker_tick)

    @staticmethod
    def _format_app_clock(seconds):
        seconds = max(0, int(seconds))
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        if hours:
            return f"{hours}h {minutes:02}m {seconds:02}s"
        if minutes:
            return f"{minutes}m {seconds:02}s"
        return f"{seconds}s"

    def _update_app_clocks(self):
        self.app_clock_after = None
        active_key = self.recording_app.casefold() if self.recording_app else None
        live_extra = max(0, time.monotonic() - self.last_sample) if active_key else 0
        for key, label in tuple(self.app_clock_labels.items()):
            if label.winfo_exists():
                seconds = self.app_daily_totals.get(key, 0)
                if key == active_key:
                    seconds += live_extra
                label.config(text=self._format_app_clock(seconds))
        self.app_clock_after = self.root.after(500, self._update_app_clocks)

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
        self.app_daily_totals = {
            app.casefold(): seconds for app, seconds in self.db.execute(
                "SELECT app,seconds FROM target_activity WHERE day=?", (today,))
        }
        focus = self.db.execute("SELECT COALESCE(SUM(seconds),0) FROM focus_sessions WHERE day=?",
                                (today,)).fetchone()[0]
        self.focus_total.config(text=self._format_time(focus))
        self.tracker_button.config(
            text="Theo dõi app",
            image=icon_image(self.root, "eye" if self.tracking else "target",
                             "#ffffff" if self.tracking else MUTED, 16),
            bg=GREEN if self.tracking else CARD2,
            fg="#ffffff" if self.tracking else TEXT,
            activebackground="#7f8aff" if self.tracking else CARD2,
            activeforeground="#ffffff" if self.tracking else TEXT,
            highlightbackground="#9aa4ff" if self.tracking else STROKE)
        self.tracker_button.icon_name = "eye" if self.tracking else "target"
        self.tracker_button.tooltip_text = (
            "Theo dõi app đang bật · bấm để tắt" if self.tracking
            else "Theo dõi app đang tắt · bấm để bật")
        focus_button_bg = "#575fc7" if self.app_focus_waiting else (
            GREEN if self.app_focus_mode else CARD2)
        focus_button_text = (
            "Chờ app" if self.app_focus_waiting else
            "Chỉ tính khi dùng app")
        self.app_focus_button.config(
            text=focus_button_text,
            image=icon_image(self.root, "clock",
                             "#ffffff" if self.app_focus_mode else MUTED, 16),
            bg=focus_button_bg,
            fg="#ffffff" if self.app_focus_mode else TEXT,
            activebackground="#7f8aff" if self.app_focus_mode else CARD2,
            activeforeground="#ffffff" if self.app_focus_mode else TEXT,
            highlightbackground="#9aa4ff" if self.app_focus_mode else STROKE,
            disabledforeground="#626474",
            state="normal" if self.tracking else "disabled")
        self.app_focus_button.icon_name = "clock"
        if not self.tracking:
            self.app_focus_button.tooltip_text = (
                "Bật Theo dõi app trước để dùng chế độ này")
        elif self.app_focus_waiting:
            self.app_focus_button.tooltip_text = (
                "Đang chờ app đã chọn hoạt động · phiên tập trung tự chạy lại")
        elif self.app_focus_mode:
            self.app_focus_button.tooltip_text = (
                "Chỉ đếm phiên tập trung khi app đã chọn hoạt động · bấm để tắt")
        else:
            self.app_focus_button.tooltip_text = (
                "Chế độ tập trung theo app đang tắt · bấm để bật")
        if rebuild_app_chips:
            if self.app_clock_after is not None:
                self.root.after_cancel(self.app_clock_after)
                self.app_clock_after = None
            self.app_clock_labels = {}
            for child in self.tracked_apps_frame.winfo_children():
                child.destroy()
            for app_name in self.tracked_apps:
                key = app_name.casefold()
                is_current = bool(self.recording_app
                                  and key == self.recording_app.casefold())
                row_bg = "#3b438a" if is_current else CARD
                app_row = tk.Frame(
                    self.tracked_apps_frame, bg=row_bg, padx=9, pady=5,
                    highlightthickness=2 if is_current else 0,
                    highlightbackground="#9aa4ff" if is_current else CARD)
                app_row.pack(fill="x", pady=3)
                tk.Label(app_row, text="●" if is_current else "·", bg=row_bg,
                         fg="#ffffff" if is_current else MUTED,
                         font=("Segoe UI", 9 if is_current else 12, "bold")).pack(
                             side="left", padx=(0, 8))
                tk.Label(app_row, text=app_name, bg=row_bg,
                         fg="#ffffff" if is_current else TEXT,
                         font=("Segoe UI", 9, "bold" if is_current else "normal")).pack(
                             side="left", fill="x", expand=True)
                clock = tk.Label(app_row, text="", bg=row_bg,
                                 fg="#ffffff" if is_current else MUTED,
                                 font=("Consolas", 9, "bold"))
                clock.pack(side="right", padx=(8, 3))
                self.app_clock_labels[key] = clock
                if is_current:
                    tk.Label(app_row, text="ĐANG GHI", bg=row_bg, fg="#aeb6ff",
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
            self._update_app_clocks()
        self._draw_daily_goal()
        if redraw_heatmap:
            self._draw_heatmap()

    def _remove_tracked_app(self, app_name):
        key = app_name.casefold()
        self.tracked_apps = [name for name in self.tracked_apps if name.casefold() != app_name.casefold()]
        self.app_daily_totals.pop(key, None)
        if self.recording_app and self.recording_app.casefold() == key:
            self.recording_app = None
        if not self.tracked_apps:
            self.tracking = False
            resume_waiting = self.app_focus_waiting
            self.app_focus_mode = False
            self.app_focus_waiting = False
            self._save_setting("tracking_enabled", "0")
            self._save_setting("app_focus_mode", "0")
            self.db.commit()
            if resume_waiting:
                self._toggle_timer()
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
        self._notify("Đã xuất", f"Đã lưu nhật ký tại:\n{path}")

    def _clear_data(self):
        if self._confirm("Xóa dữ liệu",
                         "Xóa toàn bộ lịch sử hoạt động và phiên focus trên máy này?"):
            self.db.execute("DELETE FROM activity")
            self.db.execute("DELETE FROM target_activity")
            self.db.execute("DELETE FROM focus_sessions")
            self.db.execute("DELETE FROM settings")
            self.db.commit()
            self.tracking = False
            self.app_focus_mode = False
            self.app_focus_waiting = False
            self.recording_app = None
            self.tracked_apps = []
            self.app_daily_totals.clear()
            self._refresh_dashboard()

    def _close(self):
        self._hide_tooltip()
        self._dismiss_break_overlay()
        if self.tray_after is not None:
            self.root.after_cancel(self.tray_after)
        if self.tray_icon is not None:
            self.tray_icon.stop()
        if self.phase == "focus":
            self._save_focus_segment(False)
        self.tracking = False
        self.timer_running = False
        if self.timer_after:
            self.root.after_cancel(self.timer_after)
        if self.phase_pulse_after:
            self.root.after_cancel(self.phase_pulse_after)
        if self.tracker_after:
            self.root.after_cancel(self.tracker_after)
        if self.app_focus_gate_after:
            self.root.after_cancel(self.app_focus_gate_after)
        if self.app_clock_after:
            self.root.after_cancel(self.app_clock_after)
        if self.clock_after:
            self.root.after_cancel(self.clock_after)
        if self.instance_event_after:
            self.root.after_cancel(self.instance_event_after)
        self.db.close()
        if sys.platform == "win32":
            kernel32 = ctypes.windll.kernel32
            kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
            for handle_name in ("instance_event", "instance_mutex"):
                handle = getattr(self, handle_name, None)
                if handle:
                    kernel32.CloseHandle(handle)
                    setattr(self, handle_name, None)
        self.root.destroy()


if __name__ == "__main__":
    instance_mutex, instance_event, is_primary_instance = acquire_single_instance()
    if not is_primary_instance:
        raise SystemExit(0)
    if sys.platform != "win32":
        print("Theo dõi app đang dùng hiện cần Windows.")
    else:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "charcoaleat.Clocktime.Desktop")
    app_root = tk.Tk()
    app = FocusApp(app_root, instance_mutex, instance_event)
    app_root.mainloop()
