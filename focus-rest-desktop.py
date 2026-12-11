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
from tkinter import font as tkfont

from PIL import Image, ImageDraw, ImageTk
from activity_analytics import load_app_activity, load_summary
from activity_dashboard import ActivityDashboard
from cycle_planner import fit_remaining
from localization import LANGUAGES, full_date_label, month_label, set_language, tr, weekday_labels
from ui_theme import (APP_SURFACE, APP_USAGE, BG, CARD, CARD2, DIAL_APP, DIAL_FOCUS,
                      DIAL_REST, DIAL_TRACK, FOCUS, FOCUS_FILL, GLASS,
                      HEAT_INK, HEAT_LEVELS, HOVER, INSET, INTERRUPTION, MUTED, PRIMARY,
                      PRIMARY_HOVER, REST, REST_FILL, REST_SURFACE, SELECTED, STROKE, SUBTLE,
                      TEXT, TIMER_FONT, WAITING, capsule_mask, light_bands, sample_sweep,
                      shade, sweep_texture)

APP_NAME = "Focus & Nghi mat"
INSTANCE_MUTEX_NAME = "Local\\charcoaleat.Clocktime.SingleInstance"
INSTANCE_EVENT_NAME = "Local\\charcoaleat.Clocktime.ShowExisting"
DB_DIR = Path(os.environ.get("APPDATA", Path.home())) / "FocusNghiMat"
DB_PATH = DB_DIR / "focus.db"
WINDOW_WIDTH, WINDOW_HEIGHT = 824, 550
TIMER_BAR_Y, TIMER_BAR_HEIGHT = 117, 14
TRACK_SAMPLE_MS = 1000
PHASE_LABELS = {"focus": "Tập trung", "short": "Nghỉ ngắn",
                "long": "Nghỉ dài", "eye": "Nghỉ mắt"}
ICON_NAMES = {
    "clock": "clock", "play": "play", "pause": "pause", "rotate": "rotate",
    "skip": "skip", "eye": "eye", "target": "target", "chart": "chart",
    "download": "download", "trash": "trash", "check": "check",
    "calendar": "calendar", "settings": "settings", "plus": "plus", "x": "x",
    "back": "back",
}
ICON_TONES = {FOCUS: "accent", MUTED: "muted", TEXT: "light"}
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
    "gentle": ("Gió chuông", "wind-chime.wav"),
    "crystal": ("Pha lê", "crystal-glass.wav"),
    "soft-tick": ("Nhịp êm", "tic-toc.wav"),
}
LEGACY_BREAK_SOUND_NAMES = {
    "notice": "crystal", "chime": "crystal",
    "question": "soft-tick", "alert": "gentle",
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


def sound_directory():
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return root / "sounds" if getattr(sys, "frozen", False) else root / "assets" / "sounds"


def icon_image(master, name: str, color: str = TEXT, size: int = 18):
    """Load an official icon asset, rasterized from its original SVG."""
    tone = ICON_TONES.get(color, "light")
    size = min(ICON_SIZE_OPTIONS, key=lambda item: abs(item - size))
    key = (name, color, size)
    if key not in _ICON_IMAGES:
        filename = f"{ICON_NAMES[name]}-{tone}-{size}.png"
        with Image.open(icon_directory() / filename) as source:
            image = Image.new("RGBA", source.size, color)
            image.putalpha(source.convert("RGBA").getchannel("A"))
        _ICON_IMAGES[key] = ImageTk.PhotoImage(image, master=master)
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


class SoftButton(tk.Canvas):
    """Small keyboard-operable rounded control, without native Windows chrome.

    Its limited Button-compatible API keeps timer/tracker state code unchanged.
    Background rasterization only runs on interaction, resize, or state changes.
    """

    def __init__(self, parent, **options):
        self._visual = dict(text="", image="", command=None, font=("Segoe UI", 10),
                             bg=CARD2, fg=TEXT, activebackground=HOVER,
                             activeforeground=TEXT, disabledforeground=MUTED,
                             padx=12, pady=8, width=0, state="normal", radius=12,
                             highlightbackground=CARD2, highlightcolor=FOCUS,
                             highlightthickness=0, anchor="center", compound="left",
                             cursor="hand2", relief="flat", bd=0, takefocus=1)
        self._visual.update(options)
        self._hover = 0.0
        self._focused = False
        self._pressed = False
        self._motion_after = None
        self._paint_key = None
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, bd=0,
                         takefocus=self._visual["takefocus"], cursor=self._visual["cursor"])
        self.bind("<Configure>", lambda _e: self._paint())
        self.bind("<Enter>", lambda _e: self._animate_hover(1))
        self.bind("<Leave>", self._leave)
        self.bind("<FocusIn>", lambda _e: self._set_focus(True))
        self.bind("<FocusOut>", lambda _e: self._set_focus(False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Return>", lambda _e: self.invoke())
        self.bind("<space>", lambda _e: self.invoke())
        self.bind("<Destroy>", self._destroy_motion)
        self._variable = self._visual.get("textvariable")
        self._variable_trace = None
        if self._variable is not None:
            self._variable_trace = self._variable.trace_add("write", lambda *_: self._resize())
        self._resize()

    def _text(self):
        return str(self._variable.get() if self._variable is not None else self._visual["text"])

    def _resize(self):
        font_spec = self._visual["font"]
        if getattr(self, "_font_spec", None) != font_spec:
            self._font_spec = font_spec
            self._font = tkfont.Font(root=self, font=font_spec)
        text = self._text()
        image = self._visual["image"]
        image_width = image.width() if image else 0
        content_width = self._font.measure(text) + image_width + (8 if text and image else 0)
        requested = self._visual["width"]
        # tk.Button widths use pixels with an image, otherwise character cells.
        requested = requested if image else requested * self._font.measure("0")
        width = max(content_width, requested) + 2 * self._visual["padx"]
        height = max(self._font.metrics("linespace"), image.height() if image else 0)
        height = max(28, height + 2 * self._visual["pady"])
        tk.Canvas.configure(self, width=width, height=height, cursor=self._visual["cursor"])
        self._paint()

    def configure(self, cnf=None, **options):
        if cnf:
            options.update(cnf)
        if not options:
            return dict(self._visual)
        self._visual.update(options)
        self._resize()

    config = configure

    def cget(self, key):
        return self._visual[key] if key in self._visual else tk.Canvas.cget(self, key)

    def invoke(self):
        if self._visual["state"] != "disabled" and self._visual["command"]:
            self._visual["command"]()
        return "break"

    def _set_focus(self, focused):
        self._focused = focused
        self._paint()

    def _press(self, _event):
        if self._visual["state"] != "disabled":
            self.focus_set()
            self._pressed = True
            self._paint()

    def _release(self, event):
        pressed, self._pressed = self._pressed, False
        self._paint()
        if pressed and 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.invoke()

    def _leave(self, _event):
        self._pressed = False
        self._animate_hover(0)

    def _animate_hover(self, target):
        if self._motion_after:
            self.after_cancel(self._motion_after)
            self._motion_after = None
        if self._visual["state"] == "disabled":
            self._hover = 0
            self._paint()
            return
        mode = getattr(self._root(), "clocktime_motion", "full")
        if mode == "off":
            self._hover = float(target)
            self._paint()
            return
        self._hover += (target - self._hover) * 0.55
        if abs(target - self._hover) < 0.03:
            self._hover = float(target)
        self._paint()
        if self._hover != target:
            delay = 40 if mode == "subtle" else 16
            self._motion_after = self.after(delay, lambda: self._animate_hover(target))

    def _destroy_motion(self, event):
        if event.widget is self:
            if self._motion_after:
                self.after_cancel(self._motion_after)
            if self._variable is not None and self._variable_trace:
                self._variable.trace_remove("write", self._variable_trace)

    def _paint(self):
        width, height = self.winfo_width(), self.winfo_height()
        if width < 2 or height < 2:
            return
        options = self._visual
        disabled = options["state"] == "disabled"
        rgb = lambda color: tuple(value // 256 for value in self.winfo_rgb(color))
        amount = 0 if disabled else min(1, self._hover + (0.2 if self._pressed else 0))
        fill = tuple(round(a + (b - a) * amount) for a, b in
                     zip(rgb(options["bg"]), rgb(options["activebackground"])))
        outline = options["highlightcolor"] if self._focused else options["highlightbackground"]
        key = (width, height, fill, outline, self._focused, options["highlightthickness"],
               options["radius"], self.master.cget("bg"))
        if key != self._paint_key:
            self._paint_key = key
            scale = 2
            background = Image.new("RGB", (width * scale, height * scale), self.master.cget("bg"))
            draw = ImageDraw.Draw(background)
            bounds = (1, 1, width * scale - 2, height * scale - 2)
            draw.rounded_rectangle(bounds, radius=options["radius"] * scale, fill=fill)
            if options["bg"] != self.master.cget("bg"):
                mask = Image.new("L", background.size)
                ImageDraw.Draw(mask).rounded_rectangle(bounds, radius=options["radius"] * scale, fill=255)
                glaze = Image.new("RGB", background.size)
                glaze_pen = ImageDraw.Draw(glaze)
                for row in range(height * scale):
                    amount = .035 * (1 - row / max(1, height * scale - 1))
                    color = tuple(round(value + (255 - value) * amount) for value in fill)
                    glaze_pen.line((0, row, width * scale, row), fill=color)
                background.paste(glaze, (0, 0), mask)
                draw = ImageDraw.Draw(background)
            if self._focused or options["highlightthickness"]:
                draw.rounded_rectangle(bounds, radius=options["radius"] * scale,
                                       outline=outline, width=scale)
            self._surface = ImageTk.PhotoImage(background.resize((width, height), Image.Resampling.LANCZOS),
                                               master=self)
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._surface)
        text, image = self._text(), options["image"]
        text_width = self._font.measure(text)
        image_width = image.width() if image else 0
        gap = 8 if image and text else 0
        left = (width - text_width - image_width - gap) / 2
        if options["anchor"] == "w":
            left = options["padx"]
        center_y = height / 2 + (1 if self._pressed else 0)
        if image:
            self.create_image(left, center_y, anchor="w", image=image)
        color = options["disabledforeground"] if disabled else options["fg"]
        self.create_text(left + image_width + gap, center_y, anchor="w", text=text,
                         fill=color, font=self._font)


class AppUsageRow(tk.Canvas):
    """Static time-proportional background, with text drawn above the fill."""

    def __init__(self, parent, app_name, active, seconds, remove_command):
        super().__init__(parent, bg=parent.cget("bg"), height=40,
                         highlightthickness=0, bd=0, width=1)
        self.app_name = app_name
        self.active = active
        self._remove_command = remove_command
        self._remove_hover = False
        self.seconds = max(0, int(seconds))
        self._name_font = tkfont.Font(root=self, family="Segoe UI", size=9,
                                      weight="bold" if active else "normal")
        self._clock_font = tkfont.Font(root=self, family="Segoe UI", size=9, weight="bold")
        self._base = self.create_polygon(0, 0, 0, 0, smooth=True,
                                        fill=APP_SURFACE if active else INSET,
                                        outline=shade(APP_SURFACE, APP_USAGE, .43) if active else STROKE,
                                        width=1)
        self._fill = self.create_polygon(0, 0, 0, 0, smooth=True,
                                        fill=shade(APP_SURFACE, APP_USAGE, .25) if active else CARD2,
                                        outline="")
        self._status = self.create_oval(0, 0, 0, 0, fill=REST if active else SUBTLE,
                                        outline="")
        self._name = self.create_text(34, 20, anchor="w", fill=TEXT, font=self._name_font)
        self._clock = self.create_text(0, 20, anchor="e",
                                       fill=TEXT if active else MUTED, font=self._clock_font)
        self._remove_lines = (
            self.create_line(0, 0, 0, 0, fill=MUTED, width=1.4,
                             capstyle="round", tags="remove-action"),
            self.create_line(0, 0, 0, 0, fill=MUTED, width=1.4,
                             capstyle="round", tags="remove-action"),
        )
        self.bind("<Button-1>", self._click_remove)
        self.bind("<Motion>", self._track_remove_hover, add="+")
        self.bind("<Leave>", lambda _event: self._set_remove_hover(False), add="+")
        self.bind("<Configure>", lambda _event: self._draw())

    @staticmethod
    def _rounded_points(left, top, right, bottom):
        radius = min(9, max(0, (right - left) / 2), (bottom - top) / 2)
        return (left + radius, top, right - radius, top, right, top,
                right, top + radius, right, bottom - radius, right, bottom,
                right - radius, bottom, left + radius, bottom, left, bottom,
                left, bottom - radius, left, top + radius, left, top)

    @staticmethod
    def usage_fraction(seconds):
        # Not a daily target: always grows with time, with no four-hour ceiling.
        seconds = max(0, seconds)
        return seconds / (seconds + 3600)

    def set_seconds(self, seconds):
        seconds = max(0, int(seconds))
        if self.seconds != seconds:
            self.seconds = seconds
            self._draw()

    def _track_remove_hover(self, event):
        self._set_remove_hover(event.x >= max(0, self.winfo_width() - 42))

    def _click_remove(self, event):
        if event.x >= max(0, self.winfo_width() - 42):
            self._remove_command()
            return "break"

    def _set_remove_hover(self, hovered):
        hovered = bool(hovered)
        if hovered == self._remove_hover:
            return
        self._remove_hover = hovered
        color = TEXT if hovered else MUTED
        for item in self._remove_lines:
            self.itemconfigure(item, fill=color, width=2 if hovered else 1.4)
        self.configure(cursor="hand2" if hovered else "arrow")

    def _draw(self):
        width = self.winfo_width()
        if width < 2:
            return
        end = 1 + (width - 2) * self.usage_fraction(self.seconds)
        self.coords(self._base, *self._rounded_points(1, 1, width - 1, 39))
        self.coords(self._fill, *self._rounded_points(2, 2, max(2, end), 38))
        self.itemconfigure(self._fill, state="normal" if end > 2 else "hidden")
        self.coords(self._status, 15, 17, 21, 23)
        clock_text = FocusApp._format_app_clock(self.seconds)
        self.coords(self._clock, width - 48, 20)
        self.itemconfigure(self._clock, text=clock_text)
        available = max(0, width - 105 - self._clock_font.measure(clock_text))
        name = self.app_name
        if self._name_font.measure(name) > available:
            while name and self._name_font.measure(name + "…") > available:
                name = name[:-1]
            name = name + "…" if available >= self._name_font.measure("…") else ""
        self.itemconfigure(self._name, text=name)
        center_x, center_y, radius = width - 19, 20, 4
        self.coords(self._remove_lines[0], center_x - radius, center_y - radius,
                    center_x + radius, center_y + radius)
        self.coords(self._remove_lines[1], center_x + radius, center_y - radius,
                    center_x - radius, center_y + radius)


class FocusApp:
    def _preset_display_text(self, preset_name, values=None):
        values = TIMER_PRESETS.get(preset_name) if values is None else values
        if values is None:
            values = (self.focus_minutes, self.short_break_minutes,
                      self.long_break_minutes)
        base_name = tr(preset_name.split(" · ", 1)[0])
        return f"{base_name} · {values[0]} / {values[1]} / {values[2]}"

    def _preset_display_labels(self):
        return {
            name: (tr("Tùy chỉnh") if values is None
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

    def _default_plan(self):
        phases = ("focus", "short", "focus", "short", "focus", "short", "focus", "long")
        return [{"phase": phase, "seconds": self._phase_duration(phase)} for phase in phases]

    def _load_plan(self):
        rhythm = self._default_plan()
        row = self.db.execute("SELECT value FROM settings WHERE key='timeline_blocks'").fetchone()
        if row:
            try:
                blocks = json.loads(row[0])
                valid = [
                    {"phase": item["phase"], "seconds": int(item["seconds"])}
                    for item in blocks
                    if isinstance(item, dict)
                    and item.get("phase") in ("focus", "short", "long")
                    and 1 <= int(item.get("seconds", 0)) <= 14400
                ]
                if valid:
                    duration = sum(block["seconds"] for block in valid)
                    return fit_remaining(rhythm, 0, 0, duration, rhythm)
            except (TypeError, ValueError, KeyError, json.JSONDecodeError):
                pass
        self._save_plan(rhythm)
        return rhythm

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

    def _save_setting(self, key: str, value: str):
        self.db.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def _is_launch_on_startup(self):
        if sys.platform != "win32":
            return False
        try:
            import winreg
            with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Run",
                    0, winreg.KEY_QUERY_VALUE) as key:
                winreg.QueryValueEx(key, "Clocktime")
            return True
        except (FileNotFoundError, OSError, ImportError):
            return False

    def _write_launch_on_startup(self, enabled):
        if sys.platform != "win32":
            raise OSError(tr("Tự khởi động chỉ hỗ trợ trên Windows."))
        import winreg
        run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                if getattr(sys, "frozen", False):
                    command = f'"{Path(sys.executable).resolve()}"'
                else:
                    command = (f'"{Path(sys.executable).resolve()}" '
                               f'"{Path(__file__).resolve()}"')
                winreg.SetValueEx(key, "Clocktime", 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, "Clocktime")
                except FileNotFoundError:
                    pass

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
            for attribute, color in ((34, STROKE), (35, CARD), (36, TEXT)):
                value = ctypes.c_uint(int.from_bytes(bytes.fromhex(color[1:]), "little"))
                dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
        except (AttributeError, OSError):
            pass

    def _dialog_shell(self, dialog, title, parent=None, show_header=True):
        parent = parent or self.root
        dialog.title(title)
        dialog.overrideredirect(True)
        dialog.configure(bg=BG)
        dialog.resizable(False, False)
        if parent.winfo_viewable():
            dialog.transient(parent)
        shell = tk.Frame(dialog, bg=BG, highlightthickness=1,
                         highlightbackground=STROKE)
        shell.pack(fill="both", expand=True)
        if not show_header:
            return shell
        header = tk.Frame(shell, bg=BG, height=46)
        header.pack(fill="x")
        header.pack_propagate(False)
        title_label = tk.Label(header, text=title, bg=BG, fg=TEXT,
                               font=("Segoe UI", 11, "bold"), cursor="fleur")
        title_label.pack(side="left", fill="y", padx=24)
        close = self._button(header, "", dialog.destroy, icon="x", quiet=True)
        close.config(padx=8, pady=6, radius=9)
        close.tooltip_text = tr("Đóng cửa sổ")
        close.pack(side="right", padx=12)

        def begin_drag(event):
            dialog._drag_offset = (event.x_root - dialog.winfo_x(),
                                   event.y_root - dialog.winfo_y())

        def drag(event):
            offset = getattr(dialog, "_drag_offset", None)
            if offset:
                self._place_window(dialog, event.x_root - offset[0], event.y_root - offset[1])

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
        dialog.lift(parent if parent.winfo_viewable() else None)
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
            dialog.attributes("-topmost", not bool(parent.winfo_viewable()))
            # Borderless transient windows can otherwise fall behind an
            # overrideredirect owner after the temporary topmost lift.
            dialog.lift(parent if parent.winfo_viewable() else None)
            dialog.focus_force()
            preferred = getattr(dialog, "_preferred_focus", None)
            if preferred is not None and preferred.winfo_exists():
                preferred.focus_set()

        dialog.after(180, settle_dialog_stack)

    def _message_dialog(self, title, message, kind="info", confirm=False, parent=None,
                        action_label=None, destructive=False):
        parent = parent or self.root
        previous_grab = self.root.grab_current()
        result = {"value": False}
        dialog = tk.Toplevel(parent)
        dialog.withdraw()
        shell = self._dialog_shell(dialog, title, parent=parent, show_header=False)
        body = tk.Frame(shell, bg=BG, padx=28, pady=26)
        body.pack(fill="both", expand=True)

        def finish(value=False):
            result["value"] = value
            if dialog.winfo_exists():
                dialog.destroy()

        head = tk.Frame(body, bg=BG)
        head.pack(fill="x")
        if not confirm:
            close = self._button(head, "", finish, icon="x", quiet=True)
            close.config(padx=6, pady=5, radius=8)
            close.tooltip_text = tr("Đóng cửa sổ")
            close.pack(side="right", anchor="n", padx=(16, 0))
        heading = tk.Label(head, text=title, bg=BG, fg=TEXT, anchor="w",
                           justify="left", wraplength=340,
                           font=("Segoe UI", 16, "bold"), cursor="fleur")
        heading.pack(side="left", fill="x", expand=True)

        def begin_drag(event):
            dialog._drag_offset = (event.x_root - dialog.winfo_x(),
                                   event.y_root - dialog.winfo_y())

        def drag(event):
            offset = getattr(dialog, "_drag_offset", None)
            if offset:
                self._place_window(dialog, event.x_root - offset[0], event.y_root - offset[1])

        for widget in (head, heading):
            widget.bind("<ButtonPress-1>", begin_drag)
            widget.bind("<B1-Motion>", drag)
        tk.Label(body, text=message, bg=BG, fg=MUTED, justify="left",
                 anchor="w", wraplength=392, font=("Segoe UI", 10)).pack(
                     fill="x", pady=(12, 0))
        actions = tk.Frame(body, bg=BG)
        actions.pack(fill="x", pady=(26, 0))
        primary = self._button(actions, action_label or (tr("Xác nhận") if confirm else tr("Đã hiểu")),
                               lambda: finish(True), primary=True)
        primary.config(padx=18, pady=9, radius=10, font=("Segoe UI", 10, "bold"))
        if destructive:
            primary.config(bg=shade(CARD, INTERRUPTION, .35),
                           activebackground=shade(CARD, INTERRUPTION, .44))
        primary.pack(side="right")
        if confirm:
            cancel = self._button(actions, tr("Hủy"), lambda: finish(False))
            cancel.config(padx=18, pady=9, radius=10)
            cancel.pack(side="right", padx=(0, 8))
        else:
            cancel = None
        dialog.bind("<Escape>", lambda _event: finish(False))
        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        dialog.update_idletasks()
        width = max(448, dialog.winfo_reqwidth())
        height = dialog.winfo_reqheight()
        x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
        if not parent.winfo_viewable():
            work_x, work_y, work_width, work_height = self._window_work_area()
            x = work_x + (work_width - width) // 2
            y = work_y + (work_height - height) // 2
        self._place_window(dialog, x, y, width, height)
        dialog._preferred_focus = cancel if cancel is not None else primary
        self._show_modal_dialog(dialog, parent=parent)
        dialog._preferred_focus.focus_set()
        dialog.wait_window()
        if previous_grab is not None and previous_grab.winfo_exists():
            previous_grab.grab_set()
        return result["value"]

    def _notify(self, title, message, kind="info", parent=None):
        self._message_dialog(title, message, kind=kind, parent=parent)

    def _confirm(self, title, message, parent=None, action_label=None, destructive=False):
        return self._message_dialog(title, message, confirm=True, parent=parent,
                                    action_label=action_label, destructive=destructive)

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
        x, y, work_width, work_height = self._window_work_area()
        width, height = min(WINDOW_WIDTH, work_width), min(WINDOW_HEIGHT, work_height)
        self._place_window(self.root, x + (work_width - width) // 2,
                           y + (work_height - height) // 2, width, height)
        self.root.minsize(min(760, work_width), min(WINDOW_HEIGHT, work_height))
        self.root.resizable(False, False)
        self.root.configure(bg=BG)
        self.drag_offset = None
        self.tray_icon = None
        self.tray_ready = False
        self.tray_after = None
        self.hidden_to_tray = False
        self.tray_base_image = None
        self.tray_badge_state = None
        self.tray_menu_state = None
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
            CREATE TABLE IF NOT EXISTS timer_segments (
                id INTEGER PRIMARY KEY, started TEXT NOT NULL, ended TEXT NOT NULL,
                phase TEXT NOT NULL, seconds REAL NOT NULL DEFAULT 0,
                completed INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS focus_interruptions (
                id INTEGER PRIMARY KEY, started TEXT NOT NULL, ended TEXT,
                reason TEXT NOT NULL, seconds REAL NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS idx_timer_segments_started ON timer_segments(started);
            CREATE INDEX IF NOT EXISTS idx_target_activity_day ON target_activity(day);
        """)
        if not self.db.execute("SELECT 1 FROM settings WHERE key='analytics_since'").fetchone():
            self._save_setting("analytics_since", datetime.now().isoformat())
        # A crash can leave an open pause. Keep the event count but do not
        # attribute the time the app was closed to the user's interruption.
        self.db.execute("UPDATE focus_interruptions SET ended=started,seconds=0 WHERE ended IS NULL")
        self.db.commit()
        self.language = self._read_string_setting("language", "vi")
        if self.language not in LANGUAGES:
            self.language = "vi"
        set_language(self.language)
        self.analytics_segment = None
        self.focus_interruption = None
        self.analytics_cache = None
        self.analytics_dirty = True
        self.current_view = "focus"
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
        self.motion_mode = self._read_string_setting("motion_mode", "full")
        if self.motion_mode not in ("full", "subtle", "off"):
            self.motion_mode = "full"
        self.root.clocktime_motion = self.motion_mode
        self.break_overlay_opacity = self._read_int_setting(
            "break_overlay_opacity", 80, 20, 100)
        self.break_overlay_screens = self._read_string_setting("break_overlay_screens", "all")
        if self.break_overlay_screens not in ("all", "single"):
            self.break_overlay_screens = "all"
        legacy_sound_enabled = self._read_string_setting("break_sound_enabled", "1")
        legacy_sound_name = self._read_string_setting("break_sound_name", "gentle")
        legacy_sound_name = LEGACY_BREAK_SOUND_NAMES.get(legacy_sound_name, legacy_sound_name)
        self.break_start_sound_enabled = self._read_string_setting(
            "break_start_sound_enabled", legacy_sound_enabled) == "1"
        self.break_start_sound_name = self._read_string_setting(
            "break_start_sound_name", legacy_sound_name)
        self.break_start_sound_name = LEGACY_BREAK_SOUND_NAMES.get(
            self.break_start_sound_name, self.break_start_sound_name)
        if self.break_start_sound_name not in BREAK_SOUNDS:
            self.break_start_sound_name = "gentle"
        self.break_end_sound_enabled = self._read_string_setting(
            "break_end_sound_enabled", "1") == "1"
        self.break_end_sound_name = self._read_string_setting(
            "break_end_sound_name", "crystal")
        self.break_end_sound_name = LEGACY_BREAK_SOUND_NAMES.get(
            self.break_end_sound_name, self.break_end_sound_name)
        if self.break_end_sound_name not in BREAK_SOUNDS:
            self.break_end_sound_name = "crystal"
        self.break_overlay_size = self._read_string_setting(
            "break_overlay_size", "medium")
        if self.break_overlay_size not in ("compact", "medium", "large"):
            self.break_overlay_size = "medium"
        self._save_setting("break_overlay_size", self.break_overlay_size)
        self._save_setting("break_overlay_opacity", str(self.break_overlay_opacity))
        self._save_setting(
            "break_start_sound_enabled", "1" if self.break_start_sound_enabled else "0")
        self._save_setting("break_start_sound_name", self.break_start_sound_name)
        self._save_setting(
            "break_end_sound_enabled", "1" if self.break_end_sound_enabled else "0")
        self._save_setting("break_end_sound_name", self.break_end_sound_name)
        self.launch_on_startup = self._is_launch_on_startup()
        self._save_setting("launch_on_startup", "1" if self.launch_on_startup else "0")
        self.db.commit()
        self.phase_seconds = self._phase_duration(self.phase)
        self.plan_blocks = self._load_plan()
        self.timeline_step = 0
        self.phase = self.plan_blocks[0]["phase"]
        self.phase_seconds = self.plan_blocks[0]["seconds"]
        self.eye_resume_state = None
        self.clock_after = None
        self.timer_bar_hovered = False
        self.gradient_items = []
        self.remaining = self.phase_seconds
        self.timer_running = False
        self.timer_after = None
        self.timeline_animation_after = None
        self.focus_ambient_after = None
        self.focus_ambient_items = []
        self.focus_motion_time = None
        self.focus_motion_elapsed = 0.0
        self.timer_items = {}
        self.cycle_target_seconds = min(43200, sum(block["seconds"] for block in self.plan_blocks))
        self.cycle_dial_dragging = False
        self.cycle_dial_handle = None
        self.cycle_dial_items = {}
        self.timeline_tick_base = 0.0
        self.timeline_tick_started_at = None
        self.phase_pulse = 0.0
        self.phase_pulse_started_at = None
        self.phase_pulse_after = None
        self.tracker_after = None
        self.app_focus_gate_after = None
        self.app_focus_waiting = False
        self.break_overlay = None
        self.break_overlay_windows = []
        self.break_overlay_clock = None
        self.break_overlay_after = None
        self.break_overlay_reveal_after = None
        self.break_overlay_revealed_at = None
        self.break_overlay_progress = None
        self.break_overlay_progress_items = None
        self.recording_app = None
        self.app_clock_after = None
        self.app_usage_rows = {}
        self.app_daily_totals = {}
        self.last_sample = time.monotonic()
        self.last_sample_day = date.today().isoformat()
        self.tracking_seconds = 0.0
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
                        foreground=TEXT, arrowcolor=FOCUS)
        style.map("TCombobox", fieldbackground=[("readonly", CARD2)],
                  foreground=[("readonly", TEXT)], selectbackground=[("readonly", SELECTED)],
                  selectforeground=[("readonly", TEXT)])
        style.configure("TProgressbar", troughcolor=CARD2, background=FOCUS,
                        bordercolor=CARD2, lightcolor=FOCUS, darkcolor=FOCUS)
        style.configure("TCombobox", padding=7, arrowsize=14)
        style.configure("Clocktime.Vertical.TScrollbar", background=STROKE,
                        troughcolor=BG, bordercolor=BG, darkcolor=STROKE,
                        lightcolor=STROKE, arrowcolor=MUTED, arrowsize=11)
        style.map("Clocktime.Vertical.TScrollbar", background=[("active", HOVER)])

    def _button(self, parent, text, command, primary=False, icon=None, quiet=False):
        bg = PRIMARY if primary else parent.cget("bg") if quiet else CARD2
        fg = TEXT
        options = {}
        if icon:
            options = {"image": icon_image(parent, icon, fg, 16), "compound": "left"}
        button = SoftButton(parent, text=text, command=command, relief="flat",
                           bd=0, padx=11, pady=7, cursor="hand2", bg=bg, fg=fg,
                           activebackground=PRIMARY_HOVER if primary else HOVER,
                           activeforeground=fg, highlightthickness=0,
                           highlightbackground=bg, highlightcolor=FOCUS,
                           font=("Segoe UI", 10), **options)
        button.bind("<Return>", lambda _event: button.invoke())
        if icon or not text:
            button.icon_name = icon
            button.tooltip_text = {
                "rotate": tr("Đặt lại đồng hồ"),
                "skip": tr("Chuyển pha"),
                "back": tr("Quay về pha trước"),
                "check": tr("Đổi app theo dõi"),
                "plus": tr("Thêm app đang mở"),
                "settings": tr("Tùy chỉnh thời lượng"),
                "clock": tr("Đặt giờ kết thúc phiên"),
                "eye": tr("Nghỉ mắt 20 giây"),
                "x": tr("Bỏ app khỏi danh sách"),
                "download": tr("Xuất CSV"),
                "trash": tr("Xóa lịch sử"),
            }.get(icon, text or icon)
        self._bind_tooltip(button)
        return button

    def _bind_tooltip(self, widget):
        widget.bind("<Enter>", lambda _event: self._schedule_tooltip(widget), add="+")
        widget.bind("<Leave>", lambda _event: self._hide_tooltip(), add="+")

    def _schedule_tooltip(self, widget):
        self._hide_tooltip()
        self.tooltip_after = self.root.after(550, lambda: self._show_tooltip(widget))

    def _show_tooltip(self, widget):
        self.tooltip_after = None
        if not widget.winfo_exists() or not widget.winfo_viewable() or not getattr(widget, "tooltip_text", ""):
            return
        tip = tk.Toplevel(widget.winfo_toplevel())
        tip.withdraw()
        tip.overrideredirect(True)
        tip.configure(bg=STROKE)
        work_x, work_y, work_width, work_height = self._window_work_area(widget)
        tk.Label(tip, text=widget.tooltip_text, bg=CARD2, fg=TEXT, justify="left",
                 wraplength=max(1, min(360, work_width - 24)), font=("Segoe UI", 9),
                 padx=8, pady=5).pack(padx=1, pady=1)
        tip.update_idletasks()
        width, height = tip.winfo_reqwidth(), tip.winfo_reqheight()
        x = max(work_x, min(widget.winfo_rootx(), work_x + work_width - width))
        y = widget.winfo_rooty() + widget.winfo_height() + 5
        if y + height > work_y + work_height:
            y = max(work_y, widget.winfo_rooty() - height - 5)
        self._place_window(tip, x, y)
        tip.deiconify()
        tip.lift()
        self.tooltip_window = tip

    def _hide_tooltip(self):
        if getattr(self, "tooltip_after", None):
            self.root.after_cancel(self.tooltip_after)
            self.tooltip_after = None
        if getattr(self, "tooltip_window", None):
            if self.tooltip_window.winfo_exists():
                self.tooltip_window.destroy()
            self.tooltip_window = None

    def _card(self, parent, padx=20, pady=14, surface=CARD):
        return tk.Frame(parent, bg=surface, padx=padx, pady=pady,
                        highlightthickness=1, highlightbackground=STROKE)

    def _heading(self, parent, icon, title):
        row = tk.Frame(parent, bg=parent.cget("bg"))
        row.pack(fill="x")
        symbol = tk.Canvas(row, bg=row.cget("bg"), highlightthickness=0)
        symbol.pack(side="left", padx=(0, 8))
        draw_icon(symbol, icon, FOCUS, 19)
        tk.Label(row, text=title, bg=row.cget("bg"), fg=TEXT,
                 font=("Segoe UI", 12, "bold")).pack(side="left")
        return row

    def _build(self, heat_range="1 tuần", chart_state=None):
        self.main_shell = tk.Frame(self.root, bg=BG, highlightthickness=1, highlightbackground=STROKE)
        self.main_shell.pack(fill="both", expand=True)
        titlebar = tk.Frame(self.main_shell, bg=BG, height=48)
        titlebar.pack(fill="x")
        titlebar.pack_propagate(False)
        title = tk.Frame(titlebar, bg=BG, cursor="fleur")
        title.pack(side="left", fill="both", expand=True)
        tk.Label(title, image=icon_image(self.root, "clock", FOCUS, 19), bg=BG).pack(
            side="left", padx=(22, 8))
        tk.Label(title, text="Clocktime", bg=BG, fg=TEXT,
                 font=("Segoe UI", 11, "bold"), cursor="fleur").pack(side="left")
        self.date_label = tk.Label(title, bg=BG, fg=MUTED,
                                   font=("Segoe UI", 9), cursor="fleur")
        self.date_label.pack(side="left", padx=(22, 9))
        self._bind_tooltip(self.date_label)
        self.clock_label = tk.Label(title, bg=BG, fg=TEXT,
                                    font=("Segoe UI", 10, "bold"), cursor="fleur")
        self.clock_label.pack(side="left")
        for widget in (titlebar, title, *title.winfo_children()):
            widget.bind("<ButtonPress-1>", self._begin_window_drag)
            widget.bind("<B1-Motion>", self._drag_window)
        controls = tk.Frame(titlebar, bg=BG)
        controls.pack(side="right", fill="y", padx=(0, 9))
        self.break_settings_button = self._button(
            controls, "", self._open_break_settings, icon="settings", quiet=True)
        self.break_settings_button.tooltip_text = tr("Cài đặt")
        self.break_settings_button.config(padx=9, pady=5)
        self.break_settings_button.pack(side="left", padx=(0, 5), pady=8)
        for text, command, hint in (("−", self._minimize_window, tr("Thu nhỏ")),
                                    ("×", self._hide_to_tray, tr("Đóng cửa sổ"))):
            button = self._button(controls, text, command, quiet=True)
            button.tooltip_text = hint
            button.config(width=2, padx=5, pady=3, fg=MUTED, radius=8)
            button.pack(side="left", padx=1, pady=8)

        tk.Frame(self.main_shell, bg=STROKE, height=1).pack(fill="x")
        viewport = tk.Frame(self.main_shell, bg=BG)
        viewport.pack(fill="both", expand=True)
        self.page_viewport = viewport
        page_canvas = tk.Canvas(viewport, bg=BG, highlightthickness=0)
        page_canvas.pack(fill="both", expand=True)
        outer = tk.Frame(page_canvas, bg=BG, padx=22, pady=14)
        self.page = outer
        self.page_canvas = page_canvas
        page_window = page_canvas.create_window(0, 0, anchor="nw", window=outer)
        def resize_page(_event):
            page_canvas.config(scrollregion=page_canvas.bbox(page_window))

        outer.bind("<Configure>", resize_page)
        page_canvas.bind("<Configure>", lambda event: (
            page_canvas.itemconfigure(page_window, width=event.width), resize_page(event)))
        self.page_bindings = {}
        for sequence, action in (
                ("<Control-Key-1>", lambda: self._set_view("focus")),
                ("<Control-Key-2>", lambda: self._set_view("activity")),
                ("<Control-Key-3>", lambda: self._set_view("charts")),
                ("<space>", self._toggle_timer)):
            self.page_bindings[sequence] = self.root.bind(
                sequence, lambda event, command=action: self._page_shortcut(event, command), add="+")
        navigation_row = tk.Frame(outer, bg=BG)
        navigation_row.pack(fill="x", pady=(0, 11))
        navigation = tk.Frame(navigation_row, bg=INSET, padx=3, pady=3)
        navigation.pack(side="left")
        self.view_buttons = {}
        for key, label, icon in (("focus", tr("Tập trung"), "clock"),
                                 ("activity", tr("Hoạt động"), "calendar"),
                                 ("charts", tr("Biểu đồ"), "chart")):
            button = self._button(navigation, label,
                                  lambda value=key: self._set_view(value), icon=icon, quiet=True)
            button.tooltip_text = f"Ctrl + {len(self.view_buttons) + 1}"
            button.config(padx=12, pady=7, radius=8, font=("Segoe UI", 9, "bold"))
            button.pack(side="left", padx=1)
            self.view_buttons[key] = button
        self.session_status = tk.Label(navigation_row, bg=BG, fg=MUTED,
                                       font=("Segoe UI", 9), anchor="e")
        self._bind_tooltip(self.session_status)

        self.views = {name: tk.Frame(outer, bg=BG)
                      for name in ("focus", "activity", "charts")}
        timer = self.views["focus"]
        self.focus_backdrop = tk.Canvas(timer, bg=BG, highlightthickness=0)
        self.focus_backdrop.place(relwidth=1, relheight=1)
        self.focus_backdrop_tiles = self._create_light_tiles(self.focus_backdrop)
        self.focus_backdrop.bind("<Configure>", lambda _event: self._refresh_focus_ambient())
        focus_hero = self._card(timer, padx=17, pady=13, surface=GLASS)
        focus_hero.pack(fill="x", padx=12, pady=(8, 0))
        dial_panel = tk.Frame(focus_hero, bg=INSET)
        dial_panel.pack(side="right", fill="y", padx=(21, 0))
        playback_panel = tk.Frame(focus_hero, bg=GLASS)
        playback_panel.pack(side="left", fill="both", expand=True, pady=(4, 0))
        session_head = tk.Frame(playback_panel, bg=GLASS)
        session_head.pack(fill="x")
        self.phase_indicator = tk.Canvas(session_head, bg=GLASS, width=11, height=12, highlightthickness=0)
        self.phase_indicator.pack(side="left", padx=(0, 6))
        self.phase_dot = self.phase_indicator.create_oval(2, 3, 9, 10, fill="", outline=MUTED)
        self.phase_caption = tk.Label(session_head, bg=GLASS, fg=TEXT, font=("Segoe UI", 11, "bold"))
        self.phase_caption.pack(side="left")
        self.preset = tk.StringVar(value=self.timer_preset if self.timer_preset in TIMER_PRESETS else "Tùy chỉnh")
        self.preset_display = tk.StringVar(value=self._compact_preset_text())
        self.preset.trace_add("write", lambda *_: self.preset_display.set(self._compact_preset_text()))
        self.preset_button = SoftButton(session_head, textvariable=self.preset_display,
                                        command=self._show_preset_menu, bg=CARD2, fg=MUTED,
                                        padx=10, pady=4, radius=8, font=("Segoe UI", 9, "bold"))
        self.preset_button.tooltip_text = tr("Nhịp: tập trung / nghỉ ngắn / nghỉ dài (phút)")
        self._bind_tooltip(self.preset_button)
        self.preset_button.pack(side="right")
        self.timer_canvas = tk.Canvas(playback_panel, bg=GLASS, height=TIMER_BAR_Y + TIMER_BAR_HEIGHT + 3,
                                      width=1, highlightthickness=0)
        self.timer_canvas.pack(fill="x")
        self.timer_canvas.bind("<Configure>", lambda _e: self._draw_timer_bar())
        self.timer_canvas.bind("<Motion>", lambda e: self._set_timer_bar_hovered(
            TIMER_BAR_Y - 2 <= e.y <= TIMER_BAR_Y + TIMER_BAR_HEIGHT + 2))
        self.timer_canvas.bind("<Leave>", lambda _e: self._set_timer_bar_hovered(False))
        self.next_phase_label = tk.Label(playback_panel, bg=GLASS, fg=MUTED, font=("Segoe UI", 9))
        self.next_phase_label.pack(anchor="w", pady=(3, 10))
        self._bind_tooltip(self.next_phase_label)
        control_group = tk.Frame(playback_panel, bg=GLASS)
        control_group.pack(fill="x")
        self.start_button = self._button(control_group, tr("Bắt đầu"), self._toggle_timer, True, "play")
        self.start_button.config(width=105, padx=11, pady=9, radius=9,
                                 font=("Segoe UI", 10, "bold"))
        self.start_button.pack(side="left", padx=(0, 12))
        for icon, command in (("back", self._previous_phase), ("skip", self._skip_phase),
                              ("rotate", self._reset_timer), ("eye", self._start_eye_break)):
            button = self._button(control_group, "", command, icon=icon, quiet=True)
            button.config(padx=9, pady=8, image=icon_image(self.root, icon, MUTED, 17))
            button.pack(side="left", padx=(0, 3))
        self.eye_hint = tk.Label(timer, bg=BG, fg=REST, font=("Segoe UI", 9))

        self.cycle_dial = tk.Canvas(dial_panel, bg=INSET, width=240, height=238,
                                    highlightthickness=0, takefocus=1, cursor="hand2")
        self.cycle_dial.pack(expand=True)
        self.cycle_dial.tooltip_text = (
            tr("Kéo mũi tên để đổi giờ kết thúc · giữ Shift để bám theo pha.")
            + "\n" + tr("Tím: tập trung · Xanh ngọc: nghỉ (cung dày hơn)."))
        self._bind_tooltip(self.cycle_dial)
        self.cycle_dial.bind("<Button-1>", self._cycle_dial_press)
        self.cycle_dial.bind("<B1-Motion>", self._cycle_dial_drag)
        self.cycle_dial.bind("<ButtonRelease-1>", self._cycle_dial_release)
        self.cycle_dial.bind("<Escape>", self._cycle_dial_cancel)
        self.cycle_dial.bind("<Left>", lambda _e: self._cycle_dial_nudge(-300))
        self.cycle_dial.bind("<Right>", lambda _e: self._cycle_dial_nudge(300))
        self.cycle_dial.bind("<Configure>", lambda _e: self._draw_cycle_dial(force=True))
        dashboard = self._card(timer, padx=14, pady=9)
        dashboard.pack(fill="x", padx=12, pady=(14, 8))
        app_head = tk.Frame(dashboard, bg=CARD)
        app_head.pack(fill="x")
        self.apps_heading = tk.Label(app_head, text=tr("Ứng dụng"), bg=CARD, fg=TEXT,
                                     font=("Segoe UI", 11, "bold"))
        self.apps_heading.pack(side="left")
        self.target_button = self._button(app_head, "", self._select_target_app, icon="plus", quiet=True)
        self.target_button.tooltip_text = tr("Thêm ứng dụng theo dõi")
        self.target_button.config(padx=8, pady=5)
        self.target_button.pack(side="left", padx=(6, 0))
        tracking_group = tk.Frame(app_head, bg=CARD)
        tracking_group.pack(side="right")
        self.tracker_button = self._button(tracking_group, tr("Ghi giờ app"), self._toggle_tracking, quiet=True)
        self.tracker_button.config(font=("Segoe UI", 9, "bold"), radius=9)
        self.tracker_button.pack(side="left")
        tk.Frame(tracking_group, bg=STROKE, width=1, height=18).pack(side="left", padx=8)
        self.app_focus_button = self._button(tracking_group, tr("Theo app"), self._toggle_app_focus_mode, quiet=True)
        self.app_focus_button.config(radius=9, font=("Segoe UI", 9, "bold"))
        self.app_focus_button.pack(side="left")
        self.tracked_apps_frame = tk.Frame(dashboard, bg=CARD)
        self.tracked_apps_frame.pack(fill="x", pady=(8, 0))

        activity = self.views["activity"]
        stats = self._card(activity, padx=0, pady=0)
        self.activity_stats = stats
        stats.pack(fill="x", pady=(0, 12))
        stats.columnconfigure((0, 1), weight=1, uniform="stats")
        self.focus_total = self._stat_tile(stats, tr("Tập trung hôm nay"), 0, FOCUS)
        self.active_total = self._stat_tile(stats, tr("Ứng dụng hôm nay"), 1, APP_USAGE)
        self.analytics_dashboard = ActivityDashboard(self.views["charts"], self, chart_state)
        self.analytics_dashboard.pack(fill="x")
        heat = self._card(activity, padx=14, pady=12)
        self.heat_card = heat
        heat.pack(fill="x")
        heat_head = tk.Frame(heat, bg=CARD)
        heat_head.pack(fill="x")
        tk.Label(heat_head, text=tr("Lịch hoạt động"), bg=CARD, fg=TEXT,
                 font=("Segoe UI", 11, "bold")).pack(side="left")
        self.heat_range = heat_range
        range_group = tk.Frame(heat_head, bg=INSET, padx=3, pady=2)
        range_group.pack(side="right")
        self.range_buttons = {}
        for label in ("1 tuần", "1 tháng", "3 tháng"):
            button = self._button(range_group, tr(label), lambda value=label: self._set_heat_range(value), quiet=True)
            button.config(padx=12, pady=6)
            button.pack(side="left", padx=1)
            self.range_buttons[label] = button
        self.heat_canvas = tk.Canvas(heat, bg=CARD, height=189, width=1, highlightthickness=0)
        self.heat_canvas.pack(fill="x", pady=(12, 10))
        self.heat_tiles = {}
        self.heat_hover_day = None
        self.heat_canvas.bind("<Configure>", lambda _e: self._draw_heatmap())
        self.heat_canvas.bind("<Motion>", self._heatmap_pointer)
        self.heat_canvas.bind("<Leave>", lambda _e: self._set_heat_hover(None))
        actions = tk.Frame(heat, bg=CARD)
        actions.pack(fill="x")
        self.range_label = tk.Label(actions, bg=CARD, fg=MUTED, font=("Segoe UI", 9))
        self.range_label.pack(side="left")
        self._button(actions, "", self._export_csv, icon="download", quiet=True).pack(side="right")
        self._button(actions, "", self._clear_data, icon="trash", quiet=True).pack(side="right", padx=3)
        legend = tk.Frame(actions, bg=CARD)
        legend.pack(side="right", padx=18)
        tips = (tr("0 phút"), tr("1–29 phút"), tr("30 phút–1 giờ 59 phút"), tr("2 giờ–3 giờ 59 phút"), tr("Từ 4 giờ"))
        for color, text in zip(HEAT_LEVELS, tips):
            mark = tk.Canvas(legend, width=10, height=10, bg=CARD, highlightthickness=0)
            mark.pack(side="left", padx=2)
            mark.create_rectangle(0, 0, 10, 10, fill=color, outline=STROKE)
            mark.tooltip_text = text
            self._bind_tooltip(mark)
        self._set_heat_range(self.heat_range)
        self._set_view(self.current_view)
        self._tick_clock()

    def _compact_preset_text(self):
        return self._preset_display_text(self.preset.get()).split(" · ", 1)[-1]

    def _page_shortcut(self, event, command):
        """Keep shortcuts out of dialogs, entries and keyboard-operable controls."""
        if event.widget.winfo_toplevel() is not self.root or self.root.grab_current() is not None:
            return
        if isinstance(event.widget, (tk.Entry, tk.Text, ttk.Entry, SoftButton)):
            return
        if event.widget in (self.cycle_dial, self.timer_canvas, self.heat_canvas):
            return
        if self.preset_popup is not None:
            return
        command()
        return "break"

    def _set_view(self, name):
        self.current_view = name
        self._hide_tooltip()
        for key, frame in self.views.items():
            frame.pack_forget()
            button = self.view_buttons[key]
            color = FOCUS if key == name else MUTED
            button.config(bg=SELECTED if key == name else INSET, fg=color,
                          image=icon_image(self.root, button.icon_name, color, 16))
        self.views[name].pack(fill="both", expand=True)
        if name == "focus":
            self.session_status.pack_forget()
        else:
            self.session_status.pack(side="right", fill="y")
        self.page_canvas.yview_moveto(0)
        if name == "focus":
            self.root.after_idle(self._refresh_focus_ambient)
            self.root.after_idle(self._update_timeline_values)
        else:
            self._stop_focus_ambient()
        if name == "activity":
            self.root.after_idle(self._draw_heatmap)
        elif name == "charts":
            self.analytics_dashboard.refresh()
        self.root.after_idle(self._fit_window_to_content)

    def _fit_window_to_content(self):
        """Resize in place, clamping only if the window would leave the work area."""
        if not self.root.winfo_exists():
            return
        work_x, work_y, work_width, work_height = self._window_work_area()
        width, base_height = min(WINDOW_WIDTH, work_width), min(WINDOW_HEIGHT, work_height)
        # Measure the actual shell rather than assuming a title-bar height.
        chrome = self.main_shell.winfo_reqheight() - self.page_viewport.winfo_reqheight()
        requested = self.page.winfo_reqheight() + chrome
        if self.current_view == "charts":
            dashboard = self.analytics_dashboard
            plot_height = dashboard.canvas.winfo_reqheight()
            fixed_height = requested - plot_height
            # Reserve a little breathing room for pixel rounding and fit the chart
            # only after its header, KPIs and selected-day details have been built.
            requested = fixed_height + dashboard._plot_preferred_height + 4
            height = min(work_height, max(base_height, requested))
            dashboard.set_plot_height_limit(height - fixed_height - 4)
            self.page_canvas.yview_moveto(0)
        else:
            height = min(work_height, max(base_height, requested))
        x, y = self.root.winfo_x(), self.root.winfo_y()
        x = min(max(work_x, x), work_x + work_width - width)
        y = min(max(work_y, y), work_y + work_height - height)
        self.root.minsize(min(760, work_width), min(WINDOW_HEIGHT, work_height))
        if (self.root.winfo_x(), self.root.winfo_y(),
                self.root.winfo_width(), self.root.winfo_height()) != (x, y, width, height):
            self._place_window(self.root, x, y, width, height)

    def _update_apps_heading(self):
        self.apps_heading.config(text=tr("Ứng dụng · {count}", count=len(self.tracked_apps)),
                                 fg=REST if self.recording_app else TEXT)

    def _stat_tile(self, parent, caption, column, accent):
        tile = tk.Frame(parent, bg=CARD, padx=16, pady=10)
        tile.grid(row=0, column=column, sticky="nsew")
        if column:
            tk.Frame(parent, bg=STROKE, width=1).grid(row=0, column=column, sticky="nsw", pady=12)
        tk.Label(tile, text=caption, bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w")
        value = tk.Label(tile, text="—", bg=CARD, fg=accent, font=("Segoe UI", 20, "bold"))
        value.pack(anchor="w", pady=(4, 0))
        return value

    def _begin_window_drag(self, event):
        self.drag_offset = (event.x_root - self.root.winfo_x(),
                            event.y_root - self.root.winfo_y())

    def _drag_window(self, event):
        if self.drag_offset:
            x = event.x_root - self.drag_offset[0]
            y = event.y_root - self.drag_offset[1]
            self._place_window(self.root, x, y)

    @staticmethod
    def _place_window(window, x, y, width=None, height=None):
        """Use absolute desktop coordinates, including left/upper monitors.

        Tk's -X/-Y geometry means distance from the right/bottom screen edge,
        not a negative desktop position. Convert that offset explicitly.
        """
        sized = width is not None and height is not None
        actual_width = int(width if sized else window.winfo_width())
        actual_height = int(height if sized else window.winfo_height())
        if actual_width <= 1:
            actual_width = window.winfo_reqwidth()
        if actual_height <= 1:
            actual_height = window.winfo_reqheight()
        x, y = int(x), int(y)
        horizontal = f"+{x}" if x >= 0 else f"-{window.winfo_screenwidth() - actual_width - x}"
        vertical = f"+{y}" if y >= 0 else f"-{window.winfo_screenheight() - actual_height - y}"
        dimensions = f"{actual_width}x{actual_height}" if sized else ""
        window.geometry(dimensions + horizontal + vertical)

    def _window_work_area(self, widget=None):
        """Work area of the monitor containing most of the reference window."""
        if sys.platform == "win32":
            class Rect(ctypes.Structure):
                _fields_ = [(name, ctypes.c_long) for name in ("left", "top", "right", "bottom")]

            class MonitorInfo(ctypes.Structure):
                _fields_ = [("size", ctypes.c_ulong), ("monitor", Rect),
                            ("work", Rect), ("flags", ctypes.c_ulong)]

            user32 = ctypes.windll.user32
            reference = widget or self.root
            x, y = reference.winfo_rootx(), reference.winfo_rooty()
            bounds = Rect(x, y, x + max(1, reference.winfo_width()),
                          y + max(1, reference.winfo_height()))
            monitor_from_rect = user32.MonitorFromRect
            monitor_from_rect.argtypes = (ctypes.POINTER(Rect), ctypes.c_ulong)
            monitor_from_rect.restype = ctypes.c_void_p
            get_monitor_info = user32.GetMonitorInfoW
            get_monitor_info.argtypes = (ctypes.c_void_p, ctypes.POINTER(MonitorInfo))
            get_monitor_info.restype = ctypes.c_int
            # NEAREST also recovers a window after its monitor is disconnected.
            monitor = monitor_from_rect(ctypes.byref(bounds), 2)
            info = MonitorInfo()
            info.size = ctypes.sizeof(info)
            if monitor and get_monitor_info(monitor, ctypes.byref(info)):
                work = info.work
                return work.left, work.top, work.right - work.left, work.bottom - work.top
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _break_work_areas(self):
        """Enumerate active displays once per break; single follows Clocktime."""
        if self.break_overlay_screens == "all" and sys.platform == "win32":
            from ctypes import wintypes

            class MonitorInfo(ctypes.Structure):
                _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                            ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

            areas = []
            user32 = ctypes.windll.user32
            get_info = user32.GetMonitorInfoW
            get_info.argtypes = (wintypes.HMONITOR, ctypes.POINTER(MonitorInfo))
            get_info.restype = wintypes.BOOL
            callback_type = ctypes.WINFUNCTYPE(
                wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

            def collect(monitor, _dc, _rect, _data):
                info = MonitorInfo()
                info.size = ctypes.sizeof(info)
                if get_info(monitor, ctypes.byref(info)):
                    work = info.work
                    area = (work.left, work.top, work.right - work.left, work.bottom - work.top)
                    if area not in areas:
                        areas.append(area)
                return True

            enumerate_monitors = user32.EnumDisplayMonitors
            enumerate_monitors.argtypes = (wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                          callback_type, wintypes.LPARAM)
            enumerate_monitors.restype = wintypes.BOOL
            callback = callback_type(collect)
            if enumerate_monitors(None, None, callback, 0) and areas:
                return areas
        return [self._window_work_area()]

    def _minimize_window(self):
        self._stop_focus_ambient()
        if self.tray_icon is None:
            self.hidden_to_tray = False
            self.root.overrideredirect(False)
            self.root.iconify()
            return
        self.hidden_to_tray = True
        if self.tray_ready:
            try:
                self.tray_icon.visible = True
            except (OSError, ValueError):
                self.hidden_to_tray = False
                self.root.overrideredirect(False)
                self.root.iconify()
                return
        self._hide_tooltip()
        self.root.withdraw()

    def _restore_borderless_window(self, event):
        if event.widget is self.root and self.root.state() == "normal":
            self.root.after_idle(self._restore_window_style)

    def _restore_window_style(self):
        if self.root.state() == "normal":
            self.root.overrideredirect(True)
            self._set_taskbar_style()
            if self.current_view == "focus":
                self._start_focus_ambient()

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
            minutes = self._tray_badge_value()
            image = self._build_tray_badge(minutes)
            self.tray_badge_state = (minutes, self.app_focus_waiting)
            events = self.tray_events
            menu = pystray.Menu(
                # Hidden default preserves left-click restore without an Open item.
                pystray.MenuItem("", lambda _icon, _item: events.put("open"),
                                 default=True, visible=False),
                pystray.MenuItem(self._tray_short_break_label,
                                 lambda _icon, _item: None, enabled=False),
                pystray.MenuItem(self._tray_long_break_label,
                                 lambda _icon, _item: None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(lambda _item: tr("Chuyển pha tiếp theo"),
                                 lambda _icon, _item: events.put("skip")),
                pystray.MenuItem(
                    self._tray_timer_action_label,
                    lambda _icon, _item: events.put("toggle")),
                pystray.MenuItem(lambda _item: tr("Đặt lại pha hiện tại"),
                                 lambda _icon, _item: events.put("reset")),
                pystray.MenuItem(lambda _item: tr("Nghỉ mắt · 20 giây"),
                                 lambda _icon, _item: events.put("eye"),
                                 enabled=lambda _item: self.phase == "focus"),
                pystray.MenuItem(lambda _item: tr("Tùy chọn"),
                                 lambda _icon, _item: events.put("settings")),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(lambda _item: tr("Thoát Clocktime"),
                                 lambda _icon, _item: events.put("exit")),
            )
            self.tray_icon = pystray.Icon(
                "Clocktime", image, self._tray_status_title(minutes), menu)
            def tray_setup(icon):
                icon.visible = False
                events.put("ready")

            self.tray_icon.run_detached(setup=tray_setup)
            self.tray_after = self.root.after(150, self._poll_tray)
        except (ImportError, OSError):
            self.tray_icon = None

    def _tray_remaining_seconds(self):
        elapsed = self.phase_seconds * self._current_phase_progress()
        return max(0, self.phase_seconds - elapsed)

    def _tray_upcoming_breaks(self):
        """Return time to the next short break and short breaks before long."""
        if self.phase == "eye" and self.eye_resume_state:
            step = self.eye_resume_state[0]
            until_next = self.eye_resume_state[3]
        else:
            step = self.timeline_step
            until_next = self._tray_remaining_seconds()

        upcoming = self.plan_blocks[step + 1:]
        short_seconds = None
        seconds_to_long = None
        short_count_before_long = 0
        elapsed = until_next
        for block in upcoming:
            elapsed += block["seconds"]
            if block["phase"] == "short":
                if seconds_to_long is None:
                    short_count_before_long += 1
                if short_seconds is None:
                    short_seconds = elapsed
            elif block["phase"] == "long" and seconds_to_long is None:
                seconds_to_long = elapsed
        if seconds_to_long is None:
            short_count_before_long = None
        return short_seconds, short_count_before_long, seconds_to_long

    def _tray_short_break_label(self, _item=None):
        seconds, _short_count, _long_seconds = self._tray_upcoming_breaks()
        if seconds is None:
            return tr("Nghỉ ngắn tiếp theo · không còn trong phiên")
        minutes = max(1, math.ceil(seconds / 60))
        return tr("Nghỉ ngắn tiếp theo · trong khoảng {minutes} phút", minutes=minutes)

    def _tray_long_break_label(self, _item=None):
        _short_seconds, short_count, seconds = self._tray_upcoming_breaks()
        if seconds is None:
            return tr("Nghỉ dài tiếp theo · không còn trong phiên")
        if short_count:
            return tr("Nghỉ dài tiếp theo · sau {count} lần nghỉ ngắn", count=short_count)
        minutes = max(1, math.ceil(seconds / 60))
        return tr("Nghỉ dài tiếp theo · trong khoảng {minutes} phút", minutes=minutes)

    def _tray_timer_action_label(self, _item=None):
        if self.app_focus_waiting:
            return tr("Hủy chờ ứng dụng")
        if self.timer_running:
            return tr("Tạm dừng")
        return tr("Tiếp tục") if self.timeline_tick_base else tr("Bắt đầu")

    def _build_tray_badge(self, minutes):
        from PIL import Image, ImageDraw, ImageFont

        image = self.tray_base_image.copy()
        if minutes is None:
            return image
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

    def _tray_badge_value(self):
        if not self.timer_running or self.app_focus_waiting:
            return None
        return max(0, math.ceil(self.remaining / 60))

    def _tray_status_title(self, minutes):
        if minutes is not None:
            return tr("Clocktime · còn {minutes} phút", minutes=minutes)
        return tr("Clocktime · Chờ app") if self.app_focus_waiting else tr("Clocktime · Đang dừng")

    def _update_tray_badge(self):
        if self.tray_icon is None or self.tray_base_image is None:
            return
        minutes = self._tray_badge_value()
        state = (minutes, self.app_focus_waiting)
        if state == self.tray_badge_state:
            return
        self.tray_badge_state = state
        self.tray_icon.icon = self._build_tray_badge(minutes)
        self.tray_icon.title = self._tray_status_title(minutes)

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
            elif action == "resume":
                if not self.timer_running and not self.app_focus_waiting:
                    self._toggle_timer()
            elif action == "pause":
                if self.timer_running or self.app_focus_waiting:
                    self._toggle_timer()
            elif action == "toggle":
                self._toggle_timer()
            elif action == "reset":
                self._reset_timer()
            elif action == "eye":
                if self.phase == "focus":
                    self._start_eye_break()
            elif action == "skip":
                self._skip_phase()
            elif action == "settings":
                self._show_from_tray()
                self._open_break_settings()
            elif action == "exit":
                if self._confirm(tr("Thoát Clocktime?"),
                                 tr("Đồng hồ và ghi giờ ứng dụng sẽ dừng.\n"
                                 "Lịch sử đã ghi nhận vẫn được giữ lại."),
                                 action_label=tr("Thoát app")):
                    self._close()
                    return
        self.tray_after = self.root.after(150, self._poll_tray)

    def _hide_to_tray(self):
        self._stop_focus_ambient()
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
        self._fit_window_to_content()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self._update_timer_face(self._current_phase_progress())
        if self.current_view == "focus":
            self._start_focus_ambient()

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
        popup = tk.Toplevel(owner, bg=BG)
        self.preset_popup = popup
        popup.withdraw()
        popup.overrideredirect(True)
        popup.transient(owner)
        popup_shell = tk.Frame(popup, bg=BG, padx=4, pady=4)
        popup_shell.pack(fill="both", expand=True)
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
            is_selected = value == selected
            row = SoftButton(popup_shell, text=labels.get(value, value), anchor="w", padx=14, pady=7,
                             bg=SELECTED if is_selected else CARD,
                             fg=FOCUS if is_selected else TEXT,
                             activebackground=HOVER, activeforeground=TEXT,
                             radius=4, font=("Segoe UI", 9, "bold" if is_selected else "normal"), cursor="hand2",
                             highlightbackground=SELECTED,
                             highlightcolor=shade(SELECTED, FOCUS, .48),
                             command=lambda name=value: dismiss(name))
            row.pack(fill="x", padx=2, pady=2)
            rows.append(row)
            row.bind("<Return>", lambda _event, name=value: dismiss(name))
            row.bind("<FocusIn>", lambda _event, item=row: item.config(highlightthickness=1), add="+")
            row.bind("<FocusOut>", lambda _event, item=row: item.config(highlightthickness=0), add="+")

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
        font = tkfont.Font(root=popup, font=("Segoe UI", 10))
        longest_label = max((font.measure(labels.get(value, value)) for value in values), default=0)
        work_x, work_y, work_width, work_height = self._window_work_area(anchor)
        width = min(max(anchor.winfo_width(), longest_label + 52, 288),
                    max(180, work_width - 24))
        height = popup.winfo_reqheight()
        x = anchor.winfo_rootx()
        y = anchor.winfo_rooty() + anchor.winfo_height() + 3
        if y + height > work_y + work_height and anchor.winfo_rooty() - height - 3 >= work_y:
            y = anchor.winfo_rooty() - height - 3
        x = max(work_x, min(x, work_x + work_width - width))
        y = max(work_y, min(y, work_y + work_height - height))
        self._place_window(popup, x, y, width, height)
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
        self.date_label.config(text=datetime.now().strftime("%d.%m.%Y"))
        self.date_label.tooltip_text = self._date_label()
        self.clock_after = self.root.after(1000, self._tick_clock)
        self._update_timeline_values()
        if (self.current_view == "charts"
                and hasattr(self, "analytics_dashboard")
                and time.monotonic() - getattr(self, "analytics_last_refresh", 0) >= 30):
            self.analytics_last_refresh = time.monotonic()
            self.analytics_dashboard.refresh()

    @staticmethod
    def _date_label():
        return full_date_label(date.today())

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

    def _render_timer(self, force_redraw=False):
        self._sync_analytics_segment()
        text = (tr("Chờ app") if self.app_focus_waiting else
                tr("Tạm dừng") if self.timer_running else
                tr("Tiếp tục") if self.timeline_tick_base else tr("Bắt đầu"))
        icon = "pause" if self.timer_running or self.app_focus_waiting else "play"
        accent = WAITING if self.app_focus_waiting else FOCUS if self.phase == "focus" else REST
        if self.app_focus_waiting:
            button_bg = shade(GLASS, WAITING, .13)
            button_hover, border = shade(GLASS, WAITING, .22), shade(GLASS, WAITING, .43)
        elif self.timer_running:
            button_bg = shade(GLASS, accent, .14)
            button_hover, border = shade(GLASS, accent, .24), shade(GLASS, accent, .43)
        elif self.phase != "focus":
            button_bg = shade(REST_SURFACE, REST, .30)
            button_hover, border = shade(REST_SURFACE, REST, .39), button_bg
        else:
            button_bg, button_hover, border = PRIMARY, PRIMARY_HOVER, PRIMARY
        self.start_button.config(text=text, image=icon_image(self.root, icon, TEXT, 19),
                                 bg=button_bg, activebackground=button_hover,
                                 highlightthickness=int(self.timer_running or self.app_focus_waiting),
                                 highlightbackground=border)
        self.start_button.tooltip_text = (
            tr("Đang chờ app hoạt động để tự chạy lại · bấm để hủy chờ")
            if self.app_focus_waiting else
            tr("Đồng hồ đang chạy · bấm để tạm dừng") if self.timer_running else
            tr("Đồng hồ đang dừng · bấm để chạy"))
        self.start_button.icon_name = icon
        caption = (tr("Chờ app") if self.app_focus_waiting else
                   tr("Tạm dừng phiên") if not self.timer_running and self.timeline_tick_base
                   else tr(PHASE_LABELS[self.phase]))
        indicator = accent if self.timer_running or self.app_focus_waiting else MUTED
        self.phase_caption.config(text=caption, fg=indicator)
        self.phase_indicator.itemconfigure(self.phase_dot, outline=indicator,
                                           fill=indicator if self.timer_running else "")
        self._update_tray_badge()
        menu_state = (self.timer_running, self.app_focus_waiting,
                      bool(self.timeline_tick_base), self.phase)
        if self.tray_icon is not None and menu_state != self.tray_menu_state:
            self.tray_menu_state = menu_state
            self.tray_icon.update_menu()
        self._draw_timer_bar(force=force_redraw)
        self._refresh_focus_ambient()
        self._draw_cycle_dial(force=force_redraw)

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
        if (not self.timer_running or self.motion_mode == "off" or not self.gradient_items
                or not self.timer_canvas.winfo_viewable()):
            return
        self._position_gradient_band()
        self.timeline_animation_after = self.root.after(
            50 if self.motion_mode == "subtle" else 25, self._animate_gradient_band)

    def _position_gradient_band(self):
        if not self.gradient_items or "clock" not in self.timer_items:
            return
        canvas = self.timer_canvas
        width = self.timer_width - 4
        # The current phase alone determines the visible progress mask.
        filled_width = width * self._current_phase_progress()
        focus = self.phase == "focus"
        accent, base = (FOCUS, FOCUS_FILL) if focus else (REST, REST_FILL)
        track = shade(CARD2, accent, .16 if self.timer_running else .045)
        period = width * 2
        motion = self._focus_motion()
        if self.timer_running and self.motion_mode != "off":
            if self.timer_strip_texture is None or self.timer_strip_texture[0] != base:
                self.timer_strip_texture = (base, sweep_texture(period, base, shade(accent, TEXT, .36)))
            fill = sample_sweep(self.timer_strip_texture[1], width, period * (1 - (motion % 4.6) / 4.6))
        else:
            fill = Image.new("RGB", (width, 1), shade(CARD2, base, .66))
        edge = int(filled_width)
        coverage = Image.new("L", (width, 1))
        if edge:
            coverage.paste(255, (0, 0, edge, 1))
        if edge < width:
            coverage.putpixel((edge, 0), round(255 * (filled_width - edge)))
        strip = Image.composite(fill, Image.new("RGB", (width, 1), track), coverage)
        frame = strip.resize((width, TIMER_BAR_HEIGHT)).convert("RGBA")
        frame.putalpha(self.timer_strip_mask)
        if self.timer_strip_image is None:
            self.timer_strip_image = ImageTk.PhotoImage(frame, master=canvas)
            canvas.itemconfigure(self.gradient_items[0], image=self.timer_strip_image)
        else:
            self.timer_strip_image.paste(frame)

    def _pulse_phase_change(self):
        self._render_timer(force_redraw=True)

    def _phase_for_step(self, step: int) -> str:
        if 0 <= step < len(self.plan_blocks):
            return self.plan_blocks[step]["phase"]
        return self.plan_blocks[-1]["phase"]

    def _remaining_plan_seconds(self):
        remaining = self.phase_seconds * (1 - self._current_phase_progress())
        if self.phase == "eye" and self.eye_resume_state:
            remaining += self.eye_resume_state[3]
        return max(0, remaining + sum(block["seconds"]
                                     for block in self.plan_blocks[self.timeline_step + 1:]))

    def _update_cycle_dial(self, force=False):
        canvas = self.cycle_dial
        width = canvas.winfo_width()
        if width < 80:
            return
        now = datetime.now()
        seconds = (self.cycle_target_seconds if self.cycle_dial_dragging
                   else self._remaining_plan_seconds())
        finish = now + timedelta(seconds=seconds)
        start_angle = ((now.hour % 12) * 3600 + now.minute * 60 + now.second) / 43200 * 360
        key = (width, now.strftime("%H:%M:%S"), int(seconds), self.timeline_step,
               tuple((block["phase"], block["seconds"]) for block in self.plan_blocks))
        if not force and self.cycle_dial_items.get("key") == key:
            return
        self.cycle_dial_items["key"] = key
        scale, cx, cy, radius = 3, width / 2, 118, 88
        picture = Image.new("RGB", (width * scale, 238 * scale), INSET)
        pen = ImageDraw.Draw(picture)
        point = lambda angle, distance: (cx + math.sin(math.radians(angle)) * distance,
                                         cy - math.cos(math.radians(angle)) * distance)
        def line(first, last, color, thickness):
            pen.line(tuple(round(v * scale) for v in (*first, *last)), fill=color, width=thickness * scale)
        dial_track = DIAL_TRACK
        for tick in range(60):
            line(point(tick * 6, 98), point(tick * 6, 103 if tick % 5 == 0 else 100),
                 MUTED if tick % 5 == 0 else STROKE,
                 2 if tick % 5 == 0 else 1)
        box = tuple(round(v * scale) for v in (cx - radius, cy - radius, cx + radius, cy + radius))
        pen.ellipse(box, outline=dial_track, width=8 * scale)
        phase_colors = {
            "focus": DIAL_FOCUS, "short": DIAL_REST,
            "long": DIAL_REST, "eye": DIAL_APP,
        }
        budget, position = min(seconds, 43200), 0.0
        if self.cycle_dial_dragging:
            elapsed = self.phase_seconds * self._current_phase_progress()
            preview = fit_remaining(self.plan_blocks, self.timeline_step, elapsed,
                                    seconds, self._default_plan(),
                                    active_seconds=self.phase_seconds)
            spans = [(preview[self.timeline_step]["phase"],
                      preview[self.timeline_step]["seconds"] - elapsed)]
            spans += [(block["phase"], block["seconds"])
                      for block in preview[self.timeline_step + 1:]]
        elif self.phase == "eye" and self.eye_resume_state:
            resume_step, resume_phase, resume_seconds, resume_left, _ = self.eye_resume_state
            spans = [("eye", self.phase_seconds * (1 - self._current_phase_progress())),
                     (resume_phase, resume_left)]
            spans += [(block["phase"], block["seconds"])
                      for block in self.plan_blocks[resume_step + 1:]]
        else:
            spans = [(self.phase, self.phase_seconds * (1 - self._current_phase_progress()))]
            spans += [(block["phase"], block["seconds"])
                      for block in self.plan_blocks[self.timeline_step + 1:]]
        boundaries = []
        for phase, duration in spans:
            if budget <= 0:
                break
            duration = min(budget, duration)
            if duration <= 0:
                continue
            first = start_angle + position / 43200 * 360
            extent = duration / 43200 * 360
            pen.arc(box, start=first - 90, end=first - 90 + extent,
                    fill=phase_colors[phase], width=(8 if phase == "focus" else 11) * scale)
            if position > 0:
                boundaries.append(first)
            position += duration
            budget -= duration
        # Work uses a narrower violet arc, rest a fuller mint arc. A hairline
        # divider makes even short breaks readable without changing their duration.
        for boundary in boundaries:
            line(point(boundary, radius - 12), point(boundary, radius + 1), INSET, 1)
        endpoint = start_angle + seconds / 43200 * 360
        hand = point(endpoint, radius - 7)
        accent = WAITING if self.app_focus_waiting else FOCUS if self.phase == "focus" else REST
        line((cx, cy), point(start_angle, radius - 15), MUTED, 1)
        line((cx, cy), hand, shade(INSET, accent, .42), 5)
        line((cx, cy), hand, accent, 3)
        pen.ellipse(tuple(round(v * scale) for v in (cx - 54, cy - 54, cx + 54, cy + 54)), fill=INSET)
        x, y = point(start_angle, radius - 4)
        radial = (math.sin(math.radians(start_angle)), -math.cos(math.radians(start_angle)))
        tangent = (math.cos(math.radians(start_angle)), math.sin(math.radians(start_angle)))
        marker = [(x + radial[0] * 3.5, y + radial[1] * 3.5),
                  (x + tangent[0] * 2.8, y + tangent[1] * 2.8),
                  (x - radial[0] * 3.5, y - radial[1] * 3.5),
                  (x - tangent[0] * 2.8, y - tangent[1] * 2.8)]
        pen.polygon([(round(px * scale), round(py * scale)) for px, py in marker],
                    fill=TEXT)
        tangent = (math.cos(math.radians(endpoint)), math.sin(math.radians(endpoint)))
        tip = point(endpoint, radius - 4)
        base = point(endpoint, radius + 4)
        arrow = [tip, (base[0] + tangent[0] * 4.2, base[1] + tangent[1] * 4.2),
                 (base[0] - tangent[0] * 4.2, base[1] - tangent[1] * 4.2)]
        pen.polygon([(round(ax * scale), round(ay * scale)) for ax, ay in arrow],
                    fill=shade(SELECTED, accent, .35), outline=shade(SELECTED, accent, .55))
        self.cycle_dial_handle = hand
        image = picture.resize((width, 238), Image.Resampling.LANCZOS)
        if "image" not in self.cycle_dial_items:
            self.cycle_dial_items["image"] = ImageTk.PhotoImage(image, master=canvas)
            self.cycle_dial_items["background"] = canvas.create_image(0, 0, anchor="nw",
                image=self.cycle_dial_items["image"])
            for hour in (12, 3, 6, 9):
                x, y = point(hour * 30, 114)
                canvas.create_text(x, y, text=str(hour), fill=TEXT,
                                   font=("Segoe UI", 9, "bold"))
            self.cycle_dial_items["caption"] = canvas.create_text(cx, cy - 20, text=tr("KẾT THÚC"),
                fill=MUTED, font=("Segoe UI", 8, "bold"))
            self.cycle_dial_items["end"] = canvas.create_text(cx, cy + 1, fill=TEXT,
                font=("Segoe UI", 24, "bold"))
            self.cycle_dial_items["duration"] = canvas.create_text(cx, cy + 29, fill=MUTED,
                font=("Segoe UI", 9))
        else:
            self.cycle_dial_items["image"].paste(image)
        day_offset = (finish.date() - now.date()).days
        canvas.itemconfigure(self.cycle_dial_items["end"], text=f"{finish:%H:%M}")
        duration_text = self._format_time(math.ceil(seconds / 60) * 60)
        if day_offset:
            duration_text += tr(" · +{days} ngày", days=day_offset)
        canvas.itemconfigure(self.cycle_dial_items["duration"], text=duration_text,
                             fill=MUTED)
    def _cycle_dial_press(self, event):
        self._hide_tooltip()
        if self.phase == "eye" or self.cycle_dial_handle is None:
            return
        cx, cy = self.cycle_dial.winfo_width() / 2, 118
        distance = math.hypot(event.x - cx, event.y - cy)
        if not 55 <= distance <= 109:
            return
        self.cycle_dial.focus_set()
        self.cycle_dial_dragging = True
        self.cycle_target_seconds = max(60, self._remaining_plan_seconds())
        self.cycle_dial_drag_angle = math.degrees(math.atan2(event.x - cx, cy - event.y))
        self.cycle_dial_drag_base = self.cycle_target_seconds

    def _cycle_dial_drag(self, event):
        if not self.cycle_dial_dragging:
            return
        cx, cy = self.cycle_dial.winfo_width() / 2, 118
        angle = math.degrees(math.atan2(event.x - cx, cy - event.y))
        delta = (angle - self.cycle_dial_drag_angle + 180) % 360 - 180
        self.cycle_dial_drag_angle = angle
        self.cycle_dial_drag_base = min(43200, max(60, self.cycle_dial_drag_base + delta / 360 * 43200))
        if event.state & 0x0001:
            boundaries = self._cycle_phase_boundaries()
            if boundaries:
                self.cycle_target_seconds = min(
                    boundaries, key=lambda seconds: abs(seconds - self.cycle_dial_drag_base))
            else:
                self.cycle_target_seconds = max(60, round(self.cycle_dial_drag_base / 300) * 300)
        else:
            self.cycle_target_seconds = max(60, round(self.cycle_dial_drag_base / 300) * 300)
        self._update_cycle_dial(force=True)

    def _cycle_phase_boundaries(self):
        elapsed = self.phase_seconds * self._current_phase_progress()
        preview = fit_remaining(self.plan_blocks, self.timeline_step, elapsed,
                                43200, self._default_plan(), active_seconds=self.phase_seconds)
        offsets = []
        duration = 0.0
        for index, block in enumerate(preview[self.timeline_step:], start=self.timeline_step):
            duration += (block["seconds"] - elapsed if index == self.timeline_step
                         else block["seconds"])
            snapped = round(duration)
            if 60 <= snapped <= 43200:
                offsets.append(snapped)
        return offsets

    def _cycle_dial_release(self, _event=None):
        if not self.cycle_dial_dragging:
            return
        self.cycle_dial_dragging = False
        self._fit_cycle_target(self.cycle_target_seconds)

    def _cycle_dial_cancel(self, _event=None):
        self.cycle_dial_dragging = False
        self._update_cycle_dial(force=True)
        return "break"

    def _cycle_dial_nudge(self, seconds):
        if self.phase != "eye":
            self._fit_cycle_target(min(43200, max(60, self._remaining_plan_seconds() + seconds)))
        return "break"

    def _fit_cycle_target(self, seconds):
        elapsed = self.phase_seconds * self._current_phase_progress()
        self.plan_blocks = fit_remaining(self.plan_blocks, self.timeline_step, elapsed,
                                         seconds, self._default_plan(),
                                         active_seconds=self.phase_seconds)
        self.phase_seconds = self.plan_blocks[self.timeline_step]["seconds"]
        self.timeline_tick_base = elapsed
        self.timeline_tick_started_at = time.monotonic() if self.timer_running else None
        self.remaining = max(0, math.ceil(self.phase_seconds - elapsed))
        self._save_plan()
        self._render_timer(force_redraw=True)

    def _draw_cycle_dial(self, force=False):
        if not hasattr(self, "cycle_dial") or not self.cycle_dial.winfo_exists():
            return
        self._update_cycle_dial(force)

    def _draw_timer_bar(self, force=False):
        canvas = self.timer_canvas
        width = canvas.winfo_width()
        if width < 80 or (not force and self.timer_items and self.timer_width == width):
            return
        if self.timeline_animation_after:
            self.root.after_cancel(self.timeline_animation_after)
            self.timeline_animation_after = None
        self._stop_focus_ambient()
        canvas.delete("all")
        self.timer_width = width
        self.timer_items = {}
        self.focus_ambient_items = self._create_light_tiles(canvas)
        self.timer_items["clock"] = canvas.create_text(
            0, 61, anchor="w", fill=TEXT,
            font=(TIMER_FONT, -min(92, max(38, round(width * .27)))))
        self.timer_strip_image = None
        self.timer_strip_texture = None
        self.timer_strip_mask = capsule_mask(width - 4, TIMER_BAR_HEIGHT)
        self.gradient_items = [canvas.create_image(2, TIMER_BAR_Y, anchor="nw", tags=("gradient",))]
        canvas.tag_raise(self.timer_items["clock"])
        self._update_timer_face(self._current_phase_progress())
        self._start_focus_ambient()

    def _start_focus_ambient(self):
        if (self.focus_ambient_after is not None or self.current_view != "focus"
                or self.motion_mode == "off" or not self.timer_canvas.winfo_viewable()):
            return
        self._animate_focus_ambient()

    def _refresh_focus_ambient(self):
        if not self.timer_running or self.motion_mode == "off":
            self._stop_focus_ambient()
        self._draw_focus_lights(self._focus_motion())
        self._start_focus_ambient()

    def _stop_focus_ambient(self):
        if self.focus_ambient_after is not None:
            self.root.after_cancel(self.focus_ambient_after)
            self.focus_ambient_after = None
        if self.focus_motion_time is not None:
            self.focus_motion_elapsed += time.monotonic() - self.focus_motion_time
            self.focus_motion_time = None

    def _focus_light(self):
        if self.app_focus_waiting:
            return WAITING, .44
        return (FOCUS, .72) if self.phase == "focus" else (REST, .76)

    def _create_light_tiles(self, canvas):
        return [{"item": canvas.create_image(0, 0, anchor="nw"),
                 "fraction": fraction, "speed": speed, "offset": phase, "size": None}
                for fraction, speed, phase in (
                    (.12, .060, .03), (.30, .043, .51), (.47, .081, .27),
                    (.66, .052, .76), (.82, .067, .42), (.94, .036, .91))]

    def _draw_light_tiles(self, canvas, tiles, motion, base, accent, strength):
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if min(width, height) < 2:
            return
        band_height = max(5, round(height * .27))
        tile_width = max(200, min(540, round(width * .48)))
        key = (tile_width, band_height, base, accent, round(strength * 100))
        for tile in tiles:
            if tile["size"] != key:
                image = light_bands((tile_width, band_height), base, accent, round(strength * 100))
                tile["photo"] = ImageTk.PhotoImage(image, master=canvas)
                canvas.itemconfigure(tile["item"], image=tile["photo"])
                tile["size"] = key
            travel = (motion * tile["speed"] + tile["offset"]) % 1
            x = round(travel * (width + tile_width)) - tile_width
            y = round(height * tile["fraction"]) - band_height // 2
            canvas.coords(tile["item"], x, y)

    def _draw_focus_lights(self, motion):
        if not hasattr(self, "focus_backdrop"):
            return
        accent, strength = self._focus_light()
        activity = .78 if self.timer_running else .18 if self.app_focus_waiting else .08
        if self.motion_mode == "off":
            activity *= .22
            motion = 0
        elif self.motion_mode == "subtle":
            activity *= .55
            motion *= .55
        self._draw_light_tiles(self.focus_backdrop, self.focus_backdrop_tiles,
                               motion, BG, accent, strength * activity)
        self._draw_light_tiles(self.timer_canvas, self.focus_ambient_items,
                               motion * 1.12, GLASS, accent, strength * activity * 1.28)

    def _focus_motion(self):
        if self.focus_motion_time is None:
            return self.focus_motion_elapsed
        return self.focus_motion_elapsed + time.monotonic() - self.focus_motion_time

    def _apply_motion_mode(self, mode):
        if mode not in ("full", "subtle", "off"):
            mode = "full"
        self.motion_mode = mode
        self.root.clocktime_motion = mode
        if mode == "off":
            self._stop_focus_ambient()
            if self.timeline_animation_after is not None:
                self.root.after_cancel(self.timeline_animation_after)
                self.timeline_animation_after = None
        self._refresh_focus_ambient()
        self._position_gradient_band()
        if self.motion_mode != "off" and self.timer_running and self.gradient_items:
            if self.timeline_animation_after is None:
                delay = 50 if mode == "subtle" else 25
                self.timeline_animation_after = self.root.after(delay, self._animate_gradient_band)

    def _animate_focus_ambient(self):
        self.focus_ambient_after = None
        canvas = self.timer_canvas
        if (self.current_view != "focus" or not canvas.winfo_exists()
                or not canvas.winfo_viewable()):
            self._stop_focus_ambient()
            return
        now = time.monotonic()
        running = self.timer_running
        if running and self.focus_motion_time is None:
            self.focus_motion_time = now
        motion = self.focus_motion_elapsed
        if self.focus_motion_time is not None:
            motion += now - self.focus_motion_time
        self._draw_focus_lights(motion)
        if running and self.motion_mode != "off":
            self.focus_ambient_after = self.root.after(
                50 if self.motion_mode == "subtle" else 33, self._animate_focus_ambient)

    def _update_timer_face(self, progress):
        remaining = max(0, math.ceil(self.phase_seconds * (1 - progress)))
        clock = f"{remaining // 60:02}:{remaining % 60:02}"
        state_label = (tr("Chờ app") if self.app_focus_waiting else tr("Tạm dừng phiên")
                       if not self.timer_running else tr(PHASE_LABELS[self.phase]))
        accent = WAITING if self.app_focus_waiting else FOCUS if self.phase == "focus" else REST
        self.session_status.config(text=f"{state_label}  ·  {clock}",
                                   fg=accent if self.timer_running or self.app_focus_waiting else MUTED)
        self.session_status.tooltip_text = tr("Đồng hồ tiếp tục chạy khi bạn xem lịch hoặc biểu đồ.")
        if self.timer_items:
            self.timer_canvas.itemconfigure(self.timer_items["clock"],
                                            text=f"{math.ceil(progress * 100)}%"
                                            if self.timer_bar_hovered else clock)
        if self.phase == "eye" and self.eye_resume_state:
            next_label = tr(PHASE_LABELS[self.eye_resume_state[1]])
        elif self.timeline_step + 1 < len(self.plan_blocks):
            next_label = tr(PHASE_LABELS[self.plan_blocks[self.timeline_step + 1]["phase"]])
        else:
            next_label = tr("Kết thúc phiên")
        self.next_phase_label.config(
            text=tr("Tiếp theo · {phase}", phase=next_label.lower()) if remaining else next_label)
        self.next_phase_label.tooltip_text = tr("{phase} sau {time}", phase=next_label, time=clock)
        if not self.timeline_animation_after and self.timer_canvas.winfo_viewable():
            self._position_gradient_band()
            if self.timer_running and self.gradient_items and self.motion_mode != "off":
                delay = 50 if self.motion_mode == "subtle" else 25
                self.timeline_animation_after = self.root.after(delay, self._animate_gradient_band)
        return remaining

    def _update_timeline_values(self):
        progress = self._current_phase_progress()
        self._update_timer_face(progress)
        self._draw_cycle_dial()
        self._update_tray_badge()

    def _set_timer_bar_hovered(self, hovered):
        if self.timer_bar_hovered == hovered:
            return
        self.timer_bar_hovered = bool(hovered)
        self._update_timeline_values()

    def _open_break_settings(self):
        dialog = tk.Toplevel(self.root)
        shell = self._dialog_shell(dialog, tr("Cài đặt"))
        body = tk.Frame(shell, bg=BG, padx=22, pady=16)
        body.pack(fill="both", expand=True)
        tabs = tk.Frame(body, bg=CARD, padx=3, pady=3)
        tabs.pack(anchor="w", pady=(0, 12))
        content = tk.Frame(body, bg=BG)
        content.pack(fill="x")
        general = tk.Frame(content, bg=BG)
        breaks = tk.Frame(content, bg=BG)

        def setting_switch(parent, title, variable):
            def render():
                value = variable.get()
                button.config(image=self._tracking_switch_image(value),
                              bg=SELECTED if value else CARD2)
                button.tooltip_text = f"{title} · {tr('Bật') if value else tr('Tắt')}"

            def toggle():
                variable.set(not variable.get())
                render()

            button = self._button(parent, "", toggle)
            button.config(padx=9, pady=5, radius=9)
            button.pack(side="right", padx=(12, 0))
            render()

        language_var = tk.StringVar(value=self.language)
        language_card = self._card(general, padx=16, pady=13)
        language_card.pack(fill="x")
        tk.Label(language_card, text=tr("Ngôn ngữ"), bg=CARD, fg=TEXT,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        language_choices = tk.Frame(language_card, bg=CARD)
        language_choices.pack(side="right")
        language_buttons = {}

        def choose_language(value):
            language_var.set(value)
            for key, button in language_buttons.items():
                selected = key == value
                button.config(bg=SELECTED if selected else CARD2, fg=TEXT if selected else MUTED)

        for key, label in LANGUAGES.items():
            button = self._button(language_choices, label, lambda value=key: choose_language(value))
            button.pack(side="left", padx=(5, 0))
            language_buttons[key] = button
        choose_language(self.language)

        motion_var = tk.StringVar(value=self.motion_mode)
        motion_card = self._card(general, padx=16, pady=13)
        motion_card.pack(fill="x", pady=(10, 0))
        motion_copy = tk.Frame(motion_card, bg=CARD)
        motion_copy.pack(side="left", fill="x", expand=True)
        tk.Label(motion_copy, text=tr("Chuyển động"), bg=CARD, fg=TEXT,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w")
        tk.Label(motion_copy, text=tr("Điều chỉnh hiệu ứng nền và chuyển sắc."),
                 bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 0))
        motion_row = tk.Frame(motion_card, bg=CARD)
        motion_row.pack(side="right")
        motion_buttons = {}

        def choose_motion(value):
            motion_var.set(value)
            for key, button in motion_buttons.items():
                selected = value == key
                button.config(bg=SELECTED if selected else CARD2,
                              fg=TEXT if selected else MUTED)

        for value, label in (("full", tr("Đầy đủ")), ("subtle", tr("Dịu")),
                             ("off", tr("Tắt"))):
            button = self._button(motion_row, label,
                                  lambda item=value: choose_motion(item), quiet=True)
            button.config(font=("Segoe UI", 8, "bold"), padx=8, pady=6, radius=8)
            button.pack(side="left", padx=(3, 0))
            motion_buttons[value] = button
        choose_motion(self.motion_mode)

        shortcut_card = self._card(general, padx=16, pady=12)
        shortcut_card.pack(fill="x", pady=(10, 0))
        tk.Label(shortcut_card, text=tr("Phím tắt"),
                 bg=CARD, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        tk.Label(shortcut_card,
                 text=tr("Chuyển tab: Ctrl + 1 / 2 / 3     ·     Bắt đầu / tạm dừng: Space"),
                 bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w", pady=(5, 0))

        opacity_var = tk.StringVar(value=str(self.break_overlay_opacity))
        size_var = tk.StringVar(value=self.break_overlay_size)
        screens_var = tk.StringVar(value=self.break_overlay_screens)
        appearance = self._card(breaks, padx=16, pady=14)
        appearance.pack(fill="x")
        tk.Label(appearance, text=tr("Hiển thị"), bg=CARD, fg=TEXT,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w")
        opacity_row = tk.Frame(appearance, bg=CARD)
        opacity_row.pack(fill="x", pady=(12, 10))
        tk.Label(opacity_row, text=tr("Độ hiển thị"), bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left")
        tk.Label(opacity_row, text="%", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="right", padx=(0, 6))
        opacity_entry = self._number_entry(
            opacity_row, opacity_var, 20, 100, width=4)
        opacity_entry.config(bg=CARD2, font=("Segoe UI", 10, "bold"))
        opacity_entry.pack(side="right", ipady=4, padx=(0, 6))
        tk.Frame(appearance, bg=STROKE, height=1).pack(fill="x", pady=(0, 11))
        tk.Label(appearance, text=tr("Kích thước cửa sổ nghỉ"), bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 7))
        size_row = tk.Frame(appearance, bg=CARD)
        size_row.pack(fill="x")
        size_buttons = {}

        def choose_size(value):
            size_var.set(value)
            for key, button in size_buttons.items():
                selected = key == value
                button.config(bg=SELECTED if selected else CARD2,
                              fg=TEXT if selected else MUTED,
                              activebackground=HOVER)

        for value, label in (("compact", tr("Gọn")), ("medium", tr("Vừa")), ("large", tr("Lớn"))):
            button = self._button(
                size_row, label, lambda item=value: choose_size(item))
            button.config(padx=14, pady=7, font=("Segoe UI", 9, "bold"))
            button.pack(side="left", fill="x", expand=True,
                        padx=(0, 6) if value != "large" else 0)
            size_buttons[value] = button
        choose_size(size_var.get())

        tk.Label(appearance, text=tr("Hiện cửa sổ nghỉ trên"), bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(12, 7))
        screens_row = tk.Frame(appearance, bg=CARD)
        screens_row.pack(fill="x")
        screens_buttons = {}

        def choose_screens(value):
            screens_var.set(value)
            for key, button in screens_buttons.items():
                selected = key == value
                button.config(bg=SELECTED if selected else CARD2,
                              fg=TEXT if selected else MUTED,
                              activebackground=HOVER)

        for value, label in (("all", tr("Tất cả màn hình")), ("single", tr("Một màn hình"))):
            button = self._button(screens_row, label, lambda item=value: choose_screens(item))
            button.config(padx=14, pady=7, font=("Segoe UI", 9, "bold"))
            button.pack(side="left", fill="x", expand=True,
                        padx=(0, 6) if value == "all" else 0)
            button.tooltip_text = (tr("Hiện cửa sổ nghỉ trên từng màn hình đang kết nối.")
                                   if value == "all" else tr("Chỉ hiện trên màn hình đang đặt Clocktime."))
            screens_buttons[value] = button
        choose_screens(screens_var.get())

        startup_card = self._card(general, padx=16, pady=13)
        startup_card.pack(fill="x", pady=(10, 0))
        startup_var = tk.BooleanVar(value=self.launch_on_startup)
        startup_copy = tk.Frame(startup_card, bg=CARD)
        startup_copy.pack(side="left", fill="x", expand=True)
        tk.Label(startup_copy, text=tr("Khởi động cùng Windows"), bg=CARD,
                 fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        tk.Label(startup_copy, text=tr("Tự mở Clocktime sau khi bạn đăng nhập."),
                 bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(
                     anchor="w", pady=(2, 0))
        setting_switch(startup_card, tr("Khởi động cùng Windows"), startup_var)

        sound_labels = {key: tr(value[0]) for key, value in BREAK_SOUNDS.items()}

        def build_sound_card(title, description, enabled_default, sound_default, stage):
            enabled_var = tk.BooleanVar(value=enabled_default)
            sound_var = tk.StringVar(value=sound_default)
            card = self._card(breaks, padx=16, pady=13)
            card.pack(fill="x", pady=(10, 0))
            head = tk.Frame(card, bg=CARD)
            head.pack(fill="x")
            copy = tk.Frame(head, bg=CARD)
            copy.pack(side="left", fill="x", expand=True)
            tk.Label(copy, text=title, bg=CARD, fg=TEXT,
                     font=("Segoe UI", 10, "bold")).pack(anchor="w")
            tk.Label(copy, text=description, bg=CARD, fg=MUTED,
                     font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 0))
            setting_switch(head, title, enabled_var)
            controls = tk.Frame(card, bg=CARD)
            controls.pack(fill="x", pady=(11, 0))

            def choose_sound(value):
                sound_var.set(value)
                select.config(text=sound_labels.get(value, value))

            select = self._button(
                controls, sound_labels.get(sound_default, tr("Gió chuông")),
                lambda: self._open_preset_popup(
                    select, sound_var.get(), choose_sound,
                    options=BREAK_SOUNDS, labels=sound_labels))
            select.config(anchor="w", font=("Segoe UI", 9, "bold"))
            select.pack(side="left", fill="x", expand=True)
            preview = self._button(
                controls, "", lambda: self._play_break_sound(
                    stage, sound_var.get(), force=True), icon="play")
            preview.config(padx=11, pady=8, bg=CARD2, highlightthickness=0)
            preview.tooltip_text = tr("Nghe thử âm thanh")
            preview.pack(side="right", padx=(7, 0))
            return enabled_var, sound_var

        start_sound_enabled, start_sound_var = build_sound_card(
            tr("Bắt đầu nghỉ"), tr("Báo nhẹ trước khi cửa sổ nghỉ hiện dần."),
            self.break_start_sound_enabled, self.break_start_sound_name, "start")
        end_sound_enabled, end_sound_var = build_sound_card(
            tr("Kết thúc nghỉ"), tr("Phát khi đồng hồ nghỉ chạy hết."),
            self.break_end_sound_enabled, self.break_end_sound_name, "end")

        footer = tk.Frame(body, bg=BG)
        footer.pack(fill="x", pady=(18, 0))

        def save():
            try:
                opacity = int(opacity_var.get())
                if opacity < 20 or opacity > 100:
                    raise ValueError
            except ValueError:
                self._notify(tr("Độ hiển thị không hợp lệ"),
                             tr("Nhập giá trị từ 20 đến 100%."),
                             kind="warning", parent=dialog)
                return
            if startup_var.get() != self.launch_on_startup:
                try:
                    self._write_launch_on_startup(startup_var.get())
                except (OSError, ImportError):
                    self._notify(
                        tr("Không lưu được thiết lập"),
                        tr("Windows chưa cho phép thay đổi mục khởi động."),
                        kind="warning", parent=dialog)
                    return
                self.launch_on_startup = startup_var.get()
                self._save_setting(
                    "launch_on_startup", "1" if self.launch_on_startup else "0")
            self.break_overlay_opacity = opacity
            self.break_overlay_size = size_var.get()
            self.break_overlay_screens = screens_var.get()
            self._save_setting("break_overlay_screens", self.break_overlay_screens)
            self._save_setting("break_overlay_size", self.break_overlay_size)
            self.break_start_sound_enabled = start_sound_enabled.get()
            self.break_start_sound_name = start_sound_var.get()
            self.break_end_sound_enabled = end_sound_enabled.get()
            self.break_end_sound_name = end_sound_var.get()
            self._save_setting("break_overlay_opacity", str(opacity))
            self._save_setting(
                "break_start_sound_enabled",
                "1" if self.break_start_sound_enabled else "0")
            self._save_setting("break_start_sound_name", self.break_start_sound_name)
            self._save_setting(
                "break_end_sound_enabled",
                "1" if self.break_end_sound_enabled else "0")
            self._save_setting("break_end_sound_name", self.break_end_sound_name)
            self._save_setting("language", language_var.get())
            self._save_setting("motion_mode", motion_var.get())
            self.db.commit()
            self._apply_motion_mode(motion_var.get())
            dialog.destroy()
            if language_var.get() != self.language:
                self._change_language(language_var.get())
            if self.break_overlay is not None and self.break_overlay.winfo_exists():
                self._dismiss_break_overlay()
                self._show_break_overlay(play_sound=False)

        self._button(footer, tr("Lưu"), save, primary=True).pack(side="right")
        self._button(footer, tr("Hủy"), dialog.destroy, quiet=True).pack(
            side="right", padx=(0, 8))
        sections = {general: tr("Chung"), breaks: tr("Giờ nghỉ")}
        tab_buttons = {}

        def show_section(section):
            already_open = bool(dialog.winfo_viewable())
            x, y = dialog.winfo_x(), dialog.winfo_y()
            for frame, button in tab_buttons.items():
                frame.pack_forget()
                button.config(bg=SELECTED if frame is section else CARD,
                              fg=TEXT if frame is section else MUTED)
            section.pack(fill="x")
            dialog.update_idletasks()
            width, height = max(450, dialog.winfo_reqwidth()), dialog.winfo_reqheight()
            work_x, work_y, work_w, work_h = self._window_work_area(dialog if already_open else self.root)
            if not already_open:
                x = self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2
                y = self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2
            x = max(work_x, min(x, work_x + work_w - width))
            y = max(work_y, min(y, work_y + work_h - height))
            self._place_window(dialog, x, y, width, height)

        for frame, title in sections.items():
            button = self._button(tabs, title, lambda target=frame: show_section(target), quiet=True)
            button.pack(side="left", padx=2)
            tab_buttons[frame] = button
        show_section(general)
        self._show_modal_dialog(dialog)

    def _change_language(self, language):
        """Recreate translated labels while leaving the current session intact."""
        heat_range = self.heat_range
        chart_state = self.analytics_dashboard.view_state()
        self._hide_tooltip()
        self._stop_focus_ambient()
        for attribute in ("clock_after", "timeline_animation_after"):
            callback = getattr(self, attribute)
            if callback is not None:
                self.root.after_cancel(callback)
                setattr(self, attribute, None)
        for sequence, binding in self.page_bindings.items():
            self.root.unbind(sequence, binding)
        self.main_shell.destroy()
        self.timer_items = {}
        self.gradient_items = []
        self.cycle_dial_items = {}
        self.focus_ambient_items = []
        self.timer_bar_hovered = False
        self.tray_badge_state = self.tray_menu_state = None
        self.language = language
        set_language(language)
        self._build(heat_range, chart_state)
        self._render_timer(force_redraw=True)
        self._refresh_dashboard()

    def _open_duration_settings(self, initial_preset=None):
        dialog = tk.Toplevel(self.root)
        shell = self._dialog_shell(dialog, tr("Thời lượng phiên"))
        body = tk.Frame(shell, bg=BG, padx=26, pady=22)
        body.pack(fill="both", expand=True)
        tk.Label(body, text=tr("Chọn nhịp gợi ý hoặc chỉnh từng khoảng thời gian."),
                 bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 14))
        preset_var = tk.StringVar(value=initial_preset or self.timer_preset)
        preset_display_var = tk.StringVar(
            value=self._preset_display_text(preset_var.get()))
        tk.Label(body, text=tr("NHỊP GỢI Ý"), bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(0, 6))
        preset_control = tk.Frame(body, bg=CARD2, padx=12, pady=10, cursor="hand2")
        preset_control.pack(anchor="w", fill="x", pady=(0, 18))
        preset_label = tk.Label(preset_control, textvariable=preset_display_var, bg=CARD2,
                                fg=TEXT, anchor="w", font=("Segoe UI", 10), cursor="hand2")
        preset_label.pack(side="left", fill="x", expand=True)
        fields = tk.Frame(body, bg=BG)
        fields.pack(fill="x")
        entries = []
        for label, value in ((tr("Tập trung"), self.focus_minutes),
                             (tr("Nghỉ ngắn"), self.short_break_minutes),
                             (tr("Nghỉ dài"), self.long_break_minutes)):
            row = tk.Frame(fields, bg=CARD, padx=13, pady=9)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=label, bg=CARD, fg=TEXT, anchor="w",
                     font=("Segoe UI", 10)).pack(side="left")
            value_var = tk.StringVar(value=str(value))
            tk.Label(row, text=tr("phút"), bg=CARD, fg=MUTED,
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

        for widget in (preset_control, preset_label):
            widget.bind("<Button-1>", show_preset_menu)
        footer = tk.Frame(body, bg=BG)
        footer.pack(fill="x", pady=(20, 0))

        def save():
            try:
                values = [int(item.get()) for item in entries]
                if any(value < 1 or value > 240 for value in values):
                    raise ValueError
            except ValueError:
                self._notify(tr("Thời lượng không hợp lệ"),
                             tr("Nhập số phút từ 1 đến 240."), kind="warning", parent=dialog)
                return
            if self.timer_running and self.phase == "focus":
                self._save_focus_segment(False)
            self._stop_timer_callbacks()
            self.focus_minutes, self.short_break_minutes, self.long_break_minutes = values
            named_preset = next((name for name, vals in TIMER_PRESETS.items()
                                 if vals is not None and vals == tuple(values)), None)
            self.timer_preset = named_preset or "Tùy chỉnh"
            self.preset.set(self.timer_preset)
            self.preset_display.set(self._compact_preset_text())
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

        self._button(footer, tr("Lưu"), save, primary=True).pack(side="right")
        self._button(footer, tr("Hủy"), cancel, quiet=True).pack(side="right", padx=(0, 8))
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dialog.winfo_height()) // 2
        self._place_window(dialog, x, y)
        self._show_modal_dialog(dialog)

    def _toggle_timer(self):
        if self.app_focus_waiting:
            self.app_focus_waiting = False
            self._finish_focus_interruption()
            if self.phase == "focus":
                self._save_focus_segment(False)
            self._render_timer()
            return
        if self.timer_running:
            if self.phase == "focus":
                self._start_focus_interruption("manual")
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
        if self.phase == "focus":
            self._finish_focus_interruption()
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
                self._show_eye_hint(tr("Đến lúc nghỉ mắt · nhìn xa khoảng 6 m trong 20 giây."))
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
        self._finish_focus_interruption()
        self._finish_analytics_segment(
            completed=bool(play_break_end and self.remaining <= 0))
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
                tr("Hoàn tất phiên lúc {time}.", time=datetime.now().strftime("%H:%M")))
            self._render_timer(force_redraw=True)
        else:
            self.timer_running = False
            self._activate_plan_block(next_step)
            self._toggle_timer()
        self._refresh_dashboard()

    def _reset_timer(self):
        self._finish_focus_interruption()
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
        self._finish_focus_interruption()
        self._finish_analytics_segment()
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
        self._start_focus_interruption("app_inactive")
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
                self._finish_focus_interruption()
                self._toggle_timer()
        self.app_focus_gate_after = self.root.after(650, self._app_focus_gate_tick)

    def _toggle_app_focus_mode(self):
        if not self.tracking:
            self._notify(tr("Ghi giờ app đang tắt"),
                         tr("Bật Ghi giờ app trước, rồi mới chọn chế độ Theo app."))
            return
        if not self.app_focus_mode and not self.tracked_apps:
            self._notify(tr("Chưa có app tập trung"),
                         tr("Bấm + để thêm ít nhất một app trước khi bật chế độ này."))
            return
        self.app_focus_mode = not self.app_focus_mode
        if self.app_focus_mode:
            if self.phase == "focus" and self.timer_running and not self._tracked_app_is_active():
                self._pause_for_app_focus()
        elif self.app_focus_waiting:
            self.app_focus_waiting = False
            self._finish_focus_interruption()
            self._toggle_timer()
        self._save_setting("app_focus_mode", "1" if self.app_focus_mode else "0")
        self.db.commit()
        self._refresh_dashboard()

    def _apply_break_overlay_geometry(self, overlay):
        opacity = min(1.0, max(0.2, self.break_overlay_opacity / 100))
        revealed_at = self.break_overlay_revealed_at
        fade = min(1.0, max(0.0, (time.monotonic() - revealed_at) / 0.8)) if revealed_at else 0.0
        overlay.attributes("-alpha", opacity * fade * fade * (3 - 2 * fade))
        work_x, work_y, work_width, work_height = getattr(
            overlay, "_break_work_area", None) or self._window_work_area()
        target_width, target_height = {
            "compact": (600, 480), "medium": (740, 520), "large": (900, 620),
        }.get(self.break_overlay_size, (740, 520))
        # All sizes stay windowed, inside the work area and clear of the taskbar.
        width = max(1, min(work_width - 64, max(target_width, overlay.winfo_reqwidth())))
        height = max(1, min(work_height - 64, max(target_height, overlay.winfo_reqheight())))
        x = work_x + (work_width - width) // 2
        y = work_y + (work_height - height) // 2
        self._place_window(overlay, x, y, width, height)

    def _play_break_sound(self, stage="start", sound_name=None, force=False):
        is_end = stage == "end"
        enabled = (self.break_end_sound_enabled if is_end
                   else self.break_start_sound_enabled)
        if not enabled and not force:
            return
        selected = self.break_end_sound_name if is_end else self.break_start_sound_name
        sound_name = sound_name if sound_name in BREAK_SOUNDS else selected
        try:
            import winsound
            filename = BREAK_SOUNDS.get(sound_name, BREAK_SOUNDS["gentle"])[1]
            winsound.PlaySound(
                str(sound_directory() / filename),
                winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except (OSError, RuntimeError, ImportError):
            # Missing or unsupported audio must not fall back to a system beep.
            return

    def _show_break_overlay(self, play_sound=True):
        if self.phase not in ("short", "long", "eye"):
            return
        if self.break_overlay is not None and self.break_overlay.winfo_exists():
            return
        # Sound leads the visual by 650 ms; neither delay nor fade blocks Tk.
        if play_sound:
            self._play_break_sound("start")
        self.break_overlay_revealed_at = None
        for area in self._break_work_areas():
            overlay = self._create_break_overlay(area)
            self.break_overlay_windows.append(overlay)
        self.break_overlay = self.break_overlay_windows[0]
        self.break_overlay_clock = self.break_overlay._break_clock
        self.break_overlay_progress = self.break_overlay._break_progress
        self.break_overlay_progress_items = self.break_overlay._break_items
        self.break_overlay_reveal_after = self.root.after(
            650, lambda: self._reveal_break_overlay(self.break_overlay))

    def _create_break_overlay(self, area):
        overlay = tk.Toplevel(self.root)
        overlay._break_work_area = area
        overlay.withdraw()
        overlay.overrideredirect(True)
        overlay.configure(bg=BG)
        overlay.attributes("-topmost", True)
        overlay.attributes("-alpha", 0.0)

        overlay_color = REST if self.phase in ("short", "long", "eye") else FOCUS
        glow = tk.Frame(overlay, bg=CARD, highlightthickness=1,
                        highlightbackground=shade(CARD, overlay_color, .40))
        glow.pack(fill="both", expand=True)
        surface = REST_SURFACE if overlay_color == REST else GLASS
        card = tk.Frame(glow, bg=surface, padx=28, pady=24)
        card.pack(expand=True)
        phase_title = {
            "short": tr("Đến giờ nghỉ ngắn"),
            "long": tr("Đến giờ nghỉ dài"),
            "eye": tr("Đến giờ nghỉ mắt"),
        }[self.phase]
        tk.Label(card, text=phase_title, bg=surface, fg=overlay_color,
                 font=("Segoe UI", 20, "bold")).pack()
        tk.Label(card, text=tr("Rời màn hình, thả lỏng vai và nhìn ra xa."),
                 bg=surface, fg=MUTED, wraplength=max(160, min(400, area[2] - 140)),
                 font=("Segoe UI", 10)).pack(pady=(6, 0))
        overlay._break_clock = tk.Label(
            card, text="00:00", bg=surface, fg=TEXT, font=(TIMER_FONT, 58))
        overlay._break_clock.pack(pady=(12, 6))
        overlay._break_progress = tk.Canvas(
            card, width=max(160, min(400, area[2] - 140)), height=20, bg=surface, highlightthickness=0)
        overlay._break_progress.pack(fill="x", pady=(0, 16))
        progress = overlay._break_progress
        overlay._break_items = {
            "item": progress.create_image(0, 0, anchor="nw"),
            "width": 0, "motion": 0.0, "last_frame": None, "alpha": None,
        }
        actions = tk.Frame(card, bg=surface)
        actions.pack()
        self._button(actions, tr("Ẩn cửa sổ"), self._dismiss_break_overlay).pack(side="left", padx=(0, 7))
        self._button(actions, tr("Bỏ qua nghỉ"), self._skip_break_from_overlay, quiet=True).pack(side="left")
        extend_row = tk.Frame(card, bg=surface)
        extend_row.pack(pady=(12, 0))
        tk.Label(extend_row, text=tr("Nghỉ thêm"), bg=surface, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 8))
        for label, seconds in ((tr("+30 giây"), 30), (tr("+1 phút"), 60), (tr("+3 phút"), 180)):
            button = self._button(
                extend_row, label, lambda amount=seconds: self._extend_break(amount))
            button.config(padx=10, pady=5, font=("Segoe UI", 9, "bold"))
            button.pack(side="left", padx=3)
        overlay.bind("<Escape>", lambda _event: self._dismiss_break_overlay())
        overlay.protocol("WM_DELETE_WINDOW", self._dismiss_break_overlay)
        overlay.update_idletasks()
        self._apply_break_overlay_geometry(overlay)
        return overlay

    def _reveal_break_overlay(self, overlay):
        self.break_overlay_reveal_after = None
        if self.break_overlay is not overlay or not overlay.winfo_exists():
            return
        if self.phase not in ("short", "long", "eye"):
            self._dismiss_break_overlay()
            return
        self.break_overlay_revealed_at = time.monotonic()
        for window in self.break_overlay_windows:
            window.attributes("-alpha", 0.0)
            window.deiconify()
            window.lift()
        # Do not steal keyboard focus from the foreground app on reveal.
        self._update_break_overlay()

    def _update_break_overlay(self):
        frame_started = time.monotonic()
        self.break_overlay_after = None
        overlay = self.break_overlay
        if (overlay is None or not overlay.winfo_exists()
                or self.phase not in ("short", "long", "eye")):
            self._dismiss_break_overlay()
            return
        if self.break_overlay_revealed_at is None:
            return
        fraction = self._current_phase_progress()
        remaining = max(0, math.ceil(self.phase_seconds * (1 - fraction)))
        clock_text = f"{remaining // 60:02}:{remaining % 60:02}"
        fade = (1.0 if self.motion_mode == "off" else
                min(1.0, (time.monotonic() - self.break_overlay_revealed_at) / 0.8))
        target_opacity = min(1.0, max(0.2, self.break_overlay_opacity / 100))
        alpha = target_opacity * fade * fade * (3 - 2 * fade)
        for window in self.break_overlay_windows:
            if not window.winfo_exists():
                continue
            if window._break_clock.cget("text") != clock_text:
                window._break_clock.config(text=clock_text)
            items = window._break_items
            if items["alpha"] != alpha:
                window.attributes("-alpha", alpha)
                items["alpha"] = alpha
            self._draw_break_progress(fraction, window._break_progress, items)
        interval = (0.25 if self.motion_mode == "off" else
                    1 / 30 if self.motion_mode == "subtle" and self.timer_running else
                    1 / 60 if self.timer_running or fade < 1 else 0.1)
        delay = max(1, math.ceil((interval - (time.monotonic() - frame_started)) * 1000))
        self.break_overlay_after = self.root.after(delay, self._update_break_overlay)

    def _draw_break_progress(self, fraction, canvas=None, items=None):
        canvas = self.break_overlay_progress if canvas is None else canvas
        items = self.break_overlay_progress_items if items is None else items
        if canvas is None or not items:
            return
        width = max(12, canvas.winfo_width())
        now = time.monotonic()
        if (self.timer_running and self.motion_mode != "off"
                and items["last_frame"] is not None):
            items["motion"] += now - items["last_frame"]
        items["last_frame"] = now
        if items["width"] != width:
            items["width"] = width
            period = width + 192
            items["period"] = period
            # Cache continuous, tileable per-pixel colors; no canvas segments.
            items["dim"] = sweep_texture(period, REST_SURFACE, shade(REST_SURFACE, REST, .26))
            items["lit"] = sweep_texture(period, REST_FILL, shade(REST_FILL, TEXT, .34))
            items["mask"] = capsule_mask(width, 20)
            items["background"] = Image.new("RGB", (width, 20), CARD)
            items["photo"] = ImageTk.PhotoImage(items["background"], master=canvas)
            canvas.itemconfigure(items["item"], image=items["photo"])
        # A separate monotonic motion clock avoids one-second timer corrections
        # and break extensions making the highlight jump backwards.
        offset = items["period"] * (1 - (items["motion"] % 4.8) / 4.8)
        sampled = [sample_sweep(items[key], width, offset) for key in ("dim", "lit")]
        edge = min(width, max(0.0, width * fraction))
        whole = int(edge)
        coverage = Image.new("L", (width, 1))
        if whole:
            coverage.paste(255, (0, 0, whole, 1))
        if whole < width:
            coverage.putpixel((whole, 0), round((edge - whole) * 255))
        strip = Image.composite(sampled[1], sampled[0], coverage).resize((width, 20))
        frame = Image.composite(strip, items["background"], items["mask"])
        items["photo"].paste(frame)

    def _extend_break(self, seconds):
        if self.phase not in ("short", "long", "eye") or seconds <= 0:
            return
        elapsed = self.phase_seconds * self._current_phase_progress()
        self.phase_seconds += int(seconds)
        self.timeline_tick_base = elapsed
        self.timeline_tick_started_at = time.monotonic() if self.timer_running else None
        self.remaining = max(0, math.ceil(self.phase_seconds - elapsed))
        self._render_timer(force_redraw=True)
        for window in self.break_overlay_windows:
            window._break_clock.config(
                text=f"{self.remaining // 60:02}:{self.remaining % 60:02}")

    def _dismiss_break_overlay(self):
        if self.break_overlay_reveal_after is not None:
            try:
                self.root.after_cancel(self.break_overlay_reveal_after)
            except tk.TclError:
                pass
            self.break_overlay_reveal_after = None
        if self.break_overlay_after is not None:
            try:
                self.root.after_cancel(self.break_overlay_after)
            except tk.TclError:
                pass
            self.break_overlay_after = None
        windows = self.break_overlay_windows
        self.break_overlay_windows = []
        self.break_overlay = None
        self.break_overlay_clock = None
        self.break_overlay_revealed_at = None
        self.break_overlay_progress = None
        self.break_overlay_progress_items = None
        for overlay in windows:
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
            self._notify(tr("Chưa nhận diện được app"),
                         tr("Mở app muốn theo dõi vài giây, rồi quay lại Clocktime."))
            return False
        if candidate.casefold() in {name.casefold() for name in self.tracked_apps}:
            self._notify(tr("App đã có"), tr("{app} đã nằm trong danh sách theo dõi.", app=candidate))
            return False
        if not self._confirm(tr("Thêm ứng dụng"),
                             tr("Ghi thời gian sử dụng {app} trong ngày?", app=candidate),
                             action_label=tr("Thêm app")):
            return False
        self.tracked_apps.append(candidate)
        self._save_tracked_apps()
        self._refresh_dashboard()
        return True

    def _toggle_tracking(self):
        if not self.tracked_apps:
            self._notify(tr("Chưa có app theo dõi"), tr("Bấm + ở mục Ứng dụng để chọn app đang mở."))
            return
        self.tracking = not self.tracking
        if not self.tracking:
            self._flush_tracked_time()
            self.tracking_seconds = 0.0
            self.recording_app = None
            if self.app_focus_mode:
                self.app_focus_mode = False
                self._save_setting("app_focus_mode", "0")
                if self.app_focus_waiting:
                    self.app_focus_waiting = False
                    self._toggle_timer()
        self._save_setting("tracking_enabled", "1" if self.tracking else "0")
        self.db.commit()
        self._refresh_dashboard()

    def _flush_tracked_time(self):
        app = self.recording_app
        seconds = int(self.tracking_seconds)
        if not app or not seconds:
            return False
        self.db.execute("""INSERT INTO target_activity(day,app,seconds) VALUES(?,?,?)
                ON CONFLICT(day,app) DO UPDATE SET seconds=seconds+excluded.seconds""",
                        (self.last_sample_day, app, seconds))
        self.db.commit()
        self.tracking_seconds -= seconds
        self.analytics_dirty = True
        return True

    def _tracker_tick(self):
        now = time.monotonic()
        elapsed = now - self.last_sample
        today = date.today().isoformat()
        app = get_foreground_app()
        if app:
            self.last_foreground_app = app
        targets = {name.casefold() for name in self.tracked_apps}
        recording = app if self.tracking and app in targets and idle_seconds() < 75 else None
        recording_changed = recording != self.recording_app
        day_changed = today != self.last_sample_day
        if recording_changed or day_changed:
            activity_recorded = self._flush_tracked_time()
            self.tracking_seconds = 0.0
        else:
            # Credit intervals confirmed active at both samples, excluding suspend gaps.
            if recording and 0 < elapsed <= 2.0:
                self.tracking_seconds += elapsed
            activity_recorded = self.tracking_seconds >= 5 and self._flush_tracked_time()
        self.last_sample = now
        self.last_sample_day = today
        self.recording_app = recording
        minute_key = datetime.now().strftime("%Y-%m-%d %H:%M")
        redraw_heatmap = day_changed or bool(activity_recorded and minute_key != self.last_heatmap_refresh_minute)
        if redraw_heatmap:
            self.last_heatmap_refresh_minute = minute_key
        if activity_recorded or recording_changed or day_changed:
            self._refresh_dashboard(redraw_heatmap=redraw_heatmap,
                                    rebuild_app_chips=recording_changed)
        self.tracker_after = self.root.after(TRACK_SAMPLE_MS, self._tracker_tick)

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
        live_extra = self.tracking_seconds if active_key and self.last_sample_day == date.today().isoformat() else 0
        for key, row in tuple(self.app_usage_rows.items()):
            if row.winfo_exists():
                seconds = self.app_daily_totals.get(key, 0)
                if key == active_key:
                    seconds += live_extra
                row.set_seconds(seconds)
        self.app_clock_after = self.root.after(500, self._update_app_clocks)

    def _tracking_switch_image(self, selected, enabled=True):
        key = (enabled, selected)
        if not hasattr(self, "_app_switch_images"):
            self._app_switch_images = {}
        if key not in self._app_switch_images:
            scale = 3
            picture = Image.new("RGBA", (30 * scale, 18 * scale))
            pen = ImageDraw.Draw(picture)
            track = PRIMARY if selected else STROKE if enabled else CARD2
            pen.rounded_rectangle((0, scale, 30 * scale - 1, 17 * scale), radius=8 * scale, fill=track)
            left = 16 if selected else 3
            pen.ellipse((left * scale, 3.5 * scale, (left + 11) * scale, 14.5 * scale),
                         fill=TEXT if enabled else SUBTLE)
            self._app_switch_images[key] = ImageTk.PhotoImage(
                picture.resize((30, 18), Image.Resampling.LANCZOS), master=self.root)
        return self._app_switch_images[key]

    def _refresh_dashboard(self, redraw_heatmap=True, rebuild_app_chips=True):
        today = date.today()
        self.app_daily_totals = {
            app: seconds for _, app, seconds in load_app_activity(self.db, today, today)
        }
        summary = load_summary(self.db, today, today,
                               live=self._live_analytics_segment())
        focus = summary["totals"]["focus"]
        self.focus_total.config(text=self._format_time(focus))
        self.active_total.config(text=self._format_time(summary["totals"]["app"]))
        self._update_apps_heading()
        self.tracker_button.config(
            text=tr("Ghi giờ app"),
            image=self._tracking_switch_image(self.tracking),
            bg=SELECTED if self.tracking else CARD2,
            fg=TEXT if self.tracking else MUTED)
        self.tracker_button.tooltip_text = (
            tr("Đang ghi giờ sử dụng app đã chọn khi app ở phía trước và bạn còn hoạt động · bấm để tắt")
            if self.tracking else tr("Bật ghi giờ sử dụng các app đã chọn trong ngày"))
        focus_button_bg = SELECTED if self.app_focus_mode else CARD2 if self.tracking else CARD
        self.app_focus_button.config(
            text=tr("Theo app"),
            image=self._tracking_switch_image(self.app_focus_mode, enabled=self.tracking),
            fg=TEXT if self.app_focus_mode else MUTED,
            bg=focus_button_bg,
            activebackground=HOVER,
            highlightbackground=FOCUS if self.app_focus_mode else STROKE,
            disabledforeground=MUTED,
            cursor="hand2" if self.tracking else "arrow",
            state="normal" if self.tracking else "disabled")
        if not self.tracking:
            self.app_focus_button.tooltip_text = (
                tr("Bật Ghi giờ app trước để dùng chế độ này"))
        elif self.app_focus_waiting:
            self.app_focus_button.tooltip_text = (
                tr("Đang chờ app đã chọn hoạt động · phiên tập trung tự chạy lại"))
        elif self.app_focus_mode:
            self.app_focus_button.tooltip_text = (
                tr("Chỉ đếm phiên tập trung khi app đã chọn hoạt động · bấm để tắt"))
        else:
            self.app_focus_button.tooltip_text = (
                tr("Chế độ tập trung theo app đang tắt · bấm để bật"))
        if rebuild_app_chips:
            if self.app_clock_after is not None:
                self.root.after_cancel(self.app_clock_after)
                self.app_clock_after = None
            self.app_usage_rows = {}
            for child in self.tracked_apps_frame.winfo_children():
                child.destroy()
            if not self.tracked_apps:
                tk.Label(self.tracked_apps_frame, text=tr("Chọn app bằng nút +"), bg=CARD,
                         fg=MUTED, font=("Segoe UI", 9), pady=12).pack(anchor="w")
            for app_name in self.tracked_apps:
                key = app_name.casefold()
                is_current = bool(self.recording_app
                                  and key == self.recording_app.casefold())
                app_row = AppUsageRow(
                    self.tracked_apps_frame, app_name, is_current,
                    self.app_daily_totals.get(key, 0),
                    lambda name=app_name: self._remove_tracked_app(name))
                app_row.pack(fill="x", pady=3)
                self.app_usage_rows[key] = app_row
                app_row.tooltip_text = tr(
                    "{name} · Nền tăng theo giờ đã ghi nhận (1 giờ ≈ nửa thanh).", name=app_name)
                self._bind_tooltip(app_row)
            self._update_app_clocks()
            if self.current_view == "focus":
                self.root.after_idle(self._fit_window_to_content)
        if redraw_heatmap:
            self._draw_heatmap()
            if self.current_view == "charts":
                self.analytics_dashboard.refresh()

    def _remove_tracked_app(self, app_name):
        key = app_name.casefold()
        if self.recording_app and self.recording_app.casefold() == key:
            self._flush_tracked_time()
            self.tracking_seconds = 0.0
            self.recording_app = None
        self.tracked_apps = [name for name in self.tracked_apps if name.casefold() != key]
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

    def _start_focus_interruption(self, reason):
        if self.phase != "focus" or self.focus_interruption is not None:
            return
        started = datetime.now()
        cursor = self.db.execute(
            "INSERT INTO focus_interruptions(started,reason) VALUES(?,?)",
            (started.isoformat(), reason))
        self.db.commit()
        self.focus_interruption = dict(id=cursor.lastrowid, started=started,
                                       monotonic=time.monotonic(), reason=reason)
        self.analytics_dirty = True
        if self.current_view == "charts":
            self.analytics_dashboard.refresh()

    def _live_focus_interruption(self):
        state = self.focus_interruption
        if state is None:
            return None
        seconds = max(0, time.monotonic() - state["monotonic"])
        return dict(id=state["id"], started=state["started"].isoformat(),
                    ended=(state["started"] + timedelta(seconds=seconds)).isoformat(),
                    reason=state["reason"], seconds=seconds)

    def _finish_focus_interruption(self):
        row = self._live_focus_interruption()
        if row is None:
            return
        self.db.execute(
            "UPDATE focus_interruptions SET ended=?,seconds=? WHERE id=?",
            (row["ended"], row["seconds"], row["id"]))
        self.db.commit()
        self.focus_interruption = None
        self.analytics_dirty = True
        if self.current_view == "charts":
            self.analytics_dashboard.refresh()

    def _live_analytics_segment(self):
        state = self.analytics_segment
        if state is None:
            return None
        seconds = max(0, time.monotonic() - state["monotonic"])
        return dict(id=state["id"], started=state["started"].isoformat(),
                    ended=(state["started"] + timedelta(seconds=seconds)).isoformat(),
                    phase=state["phase"], seconds=seconds, completed=0)

    def _finish_analytics_segment(self, completed=False):
        row = self._live_analytics_segment()
        if row is None:
            return
        self.db.execute("UPDATE timer_segments SET ended=?,seconds=?,completed=? WHERE id=?",
                        (row["ended"], row["seconds"], int(completed), row["id"]))
        self.db.commit()
        self.analytics_segment = None
        self.analytics_dirty = True

    def _sync_analytics_segment(self):
        state = self.analytics_segment
        if state and (not self.timer_running or state["phase"] != self.phase):
            self._finish_analytics_segment()
        if self.timer_running and self.analytics_segment is None:
            now = datetime.now()
            cursor = self.db.execute(
                "INSERT INTO timer_segments(started,ended,phase) VALUES(?,?,?)",
                (now.isoformat(), now.isoformat(), self.phase))
            self.db.commit()
            self.analytics_segment = dict(id=cursor.lastrowid, started=now,
                                          monotonic=time.monotonic(), phase=self.phase, saved=0)
            self.analytics_dirty = True
        state = self.analytics_segment
        if state and time.monotonic() - state["monotonic"] - state["saved"] >= 30:
            row = self._live_analytics_segment()
            self.db.execute("UPDATE timer_segments SET ended=?,seconds=? WHERE id=?",
                            (row["ended"], row["seconds"], row["id"]))
            self.db.commit()
            state["saved"] = row["seconds"]
            self.analytics_dirty = True

    def _set_heat_range(self, value: str):
        if value not in ("1 tuần", "1 tháng", "3 tháng"):
            return
        self.heat_range = value
        for label, button in self.range_buttons.items():
            selected = label == value
            button.configure(bg=SELECTED if selected else INSET,
                             fg=TEXT if selected else MUTED,
                             activeforeground=TEXT,
                             highlightbackground=SELECTED if selected else CARD)
        height = {"1 tuần": 83, "1 tháng": 232, "3 tháng": 189}[value]
        self.heat_canvas.configure(height=height)
        self._draw_heatmap()
        if self.current_view == "activity":
            self.root.after_idle(self._fit_window_to_content)

    @staticmethod
    def _month_label(year: int, month: int):
        return month_label(year, month)

    def _day_level(self, day: date, totals):
        minutes = totals.get(day.isoformat(), 0) // 60
        return 0 if minutes == 0 else 1 if minutes < 30 else 2 if minutes < 120 else 3 if minutes < 240 else 4

    def _draw_month_grid(self, canvas, year, month, x, y, width, compact=False):
        title_height = 23 if compact else 27
        header_height = 18 if compact else 22
        row_height = 19 if compact else 25
        row_gap = 4 if compact else 5
        pad = 4
        grid_width = width - 2 * pad
        # Calendar columns always start Monday and retain six fixed week rows.
        canvas.create_text(x + width / 2, y + title_height / 2,
                           text=self._month_label(year, month), fill=TEXT,
                           font=("Segoe UI", 10 if compact else 12, "bold"))
        weekdays = weekday_labels()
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
                                       text=str(day.day), fill=SUBTLE,
                                       font=("Segoe UI", 8 if compact else 9))
                    continue
                self._draw_heat_tile(day, today, (left, top, right, bottom), str(day.day),
                                     font_size=8 if compact else 9)

    def _draw_heat_tile(self, day, today, bounds, label, font_size=9):
        canvas = self.heat_canvas
        left, top, right, bottom = bounds
        radius = max(0, min(6, (right - left) / 2, (bottom - top) / 2))
        level = self._day_level(day, self.activity_totals)
        outline = FOCUS if day == today else STROKE if not level else ""
        tag = f"d{day.isoformat()}"
        tile = canvas.create_polygon(
            left + radius, top, right - radius, top, right, top, right, top + radius,
            right, bottom - radius, right, bottom, right - radius, bottom,
            left + radius, bottom, left, bottom, left, bottom - radius,
            left, top + radius, left, top, left + radius, top,
            smooth=True, splinesteps=12, fill=HEAT_LEVELS[level], outline=outline, tags=tag)
        color = HEAT_INK if level == 4 else TEXT if day == today or level else MUTED
        canvas.create_text((left + right) / 2, (top + bottom) / 2, text=label, fill=color,
                           font=("Segoe UI", font_size, "bold" if day == today else "normal"), tags=tag)
        self.heat_tiles[tag] = day, tile, outline

    def _heatmap_pointer(self, _event):
        tags = self.heat_canvas.gettags("current")
        self._set_heat_hover(next((tag for tag in tags if tag in self.heat_tiles), None))

    def _set_heat_hover(self, tag):
        previous = self.heat_hover_day
        if tag == previous:
            return
        if previous in self.heat_tiles:
            _, tile, outline = self.heat_tiles[previous]
            self.heat_canvas.itemconfigure(tile, outline=outline)
        self.heat_hover_day = tag
        if tag in self.heat_tiles:
            day, tile, _ = self.heat_tiles[tag]
            self.heat_canvas.itemconfigure(tile, outline=FOCUS)
            self._show_day_tip(day, self.activity_totals.get(day.isoformat(), 0))
        else:
            self.range_label.config(text=self.range_summary)

    def _draw_heatmap(self):
        if not hasattr(self, "range_label"):
            return
        canvas = self.heat_canvas
        self.heat_tiles.clear()
        self.heat_hover_day = None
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
        recorded_apps = set()
        for day, app, seconds in load_app_activity(self.db, start, end):
            self.activity_totals[day] = self.activity_totals.get(day, 0) + seconds
            if seconds:
                recorded_apps.add(app)

        width = max(280, canvas.winfo_width())
        if self.heat_range == "1 tuần":
            slot = (width - 16) / 7
            labels = weekday_labels()
            for col in range(7):
                day = start + timedelta(days=col)
                x1 = 8 + col * slot
                canvas.create_text(x1 + slot / 2, 15,
                                   text=f"{labels[col]}  {day.day}", fill=TEXT if day == today else MUTED,
                                   font=("Segoe UI", 9, "bold" if day == today else "normal"))
                y1, y2 = 30, 72
                seconds = self.activity_totals.get(day.isoformat(), 0)
                label = self._format_time(seconds) if seconds else "—"
                self._draw_heat_tile(day, today, (x1 + 4, y1, x1 + slot - 4, y2), label)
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
        if recorded_apps:
            self.range_summary = f"{self._format_time(total)}  ·  {tr('Ứng dụng · {count}', count=len(recorded_apps))}"
        else:
            self.range_summary = tr("Chưa có dữ liệu app")
        self.range_label.config(text=self.range_summary)

    def _show_day_tip(self, day: date, seconds: int):
        duration = self._format_app_clock(seconds) if seconds < 60 else self._format_time(seconds)
        self.range_label.config(text=tr("{date} · {time} hoạt động",
                                        date=day.strftime("%d/%m/%Y"), time=duration))

    def _export_csv(self):
        path = filedialog.asksaveasfilename(title=tr("Xuất nhật ký hoạt động"), defaultextension=".csv",
                                            filetypes=(("CSV", "*.csv"),),
                                            initialfile="focus-activity.csv")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow((tr("Ngày"), tr("App mục tiêu"), tr("Thời gian sử dụng app (giây)")))
            writer.writerows(self.db.execute(
                "SELECT day,app,seconds FROM target_activity ORDER BY day,app"))
            writer.writerow(())
            writer.writerow((tr("Phiên focus"),))
            writer.writerow((tr("Bắt đầu"), tr("Ngày"), tr("Thời lượng giây"), tr("Hoàn tất")))
            writer.writerows(self.db.execute("SELECT started,day,seconds,completed FROM focus_sessions ORDER BY started"))
            writer.writerow(())
            writer.writerow((tr("Quãng timer (từ bản phân tích)"),))
            writer.writerow((tr("Bắt đầu"), tr("Kết thúc"), tr("Pha"), tr("Giây"), tr("Pha hoàn tất")))
            writer.writerows(self.db.execute(
                "SELECT started,ended,phase,seconds,completed FROM timer_segments ORDER BY started"))
            writer.writerow(())
            writer.writerow((tr("Gián đoạn focus"),))
            writer.writerow((tr("Bắt đầu"), tr("Kết thúc"), tr("Lý do"), tr("Giây")))
            writer.writerows(self.db.execute(
                "SELECT started,ended,reason,seconds FROM focus_interruptions ORDER BY started"))
        self._notify(tr("Đã xuất"), tr("Đã lưu nhật ký tại:\n{path}", path=path))

    def _clear_data(self):
        if self._confirm(tr("Xóa dữ liệu"),
                         tr("Xóa toàn bộ lịch sử hoạt động và phiên focus trên máy này?"),
                         action_label=tr("Xóa dữ liệu"), destructive=True):
            self.db.execute("DELETE FROM activity")
            self.db.execute("DELETE FROM target_activity")
            self.db.execute("DELETE FROM focus_sessions")
            self.db.execute("DELETE FROM timer_segments")
            self.db.execute("DELETE FROM focus_interruptions")
            self.db.execute("DELETE FROM settings")
            self._save_setting("language", self.language)
            self.analytics_segment = None
            self.focus_interruption = None
            self._save_setting("analytics_since", datetime.now().isoformat())
            if self.focus_started is not None:
                self.focus_started = datetime.now()
                self.focus_elapsed = 0
            self._sync_analytics_segment()
            self.db.commit()
            self.tracking = False
            self.app_focus_mode = False
            self.app_focus_waiting = False
            self.recording_app = None
            self.tracking_seconds = 0.0
            self.tracked_apps = []
            self.app_daily_totals.clear()
            self._refresh_dashboard()

    def _close(self):
        self._stop_focus_ambient()
        self._flush_tracked_time()
        self._finish_focus_interruption()
        self._finish_analytics_segment()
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
        print(tr("Theo dõi app đang dùng hiện cần Windows."))
    else:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "charcoaleat.Clocktime.Desktop")
    app_root = tk.Tk()
    app = FocusApp(app_root, instance_mutex, instance_event)
    app_root.mainloop()
