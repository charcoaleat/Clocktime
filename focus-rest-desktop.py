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

APP_NAME = "Focus & Nghi mat"
INSTANCE_MUTEX_NAME = "Local\\charcoaleat.Clocktime.SingleInstance"
INSTANCE_EVENT_NAME = "Local\\charcoaleat.Clocktime.ShowExisting"
DB_DIR = Path(os.environ.get("APPDATA", Path.home())) / "FocusNghiMat"
DB_PATH = DB_DIR / "focus.db"
BG = "#141518"
CARD = BG
CARD2 = "#202226"
TEXT = "#f2f2f4"
MUTED = "#999ba5"
GREEN = "#b0a4fa"
GREEN_LEVELS = ("#222732", "#254338", "#2d5c46", "#397b58", "#62ac7b")
STROKE = "#2a2c31"
HOVER = "#2b2d33"
PRIMARY = "#6155bb"
PRIMARY_HOVER = "#7566d3"
SELECTED = "#2d2940"
PHASE_LABELS = {"focus": "Tập trung", "short": "Nghỉ ngắn",
                "long": "Nghỉ dài", "eye": "Nghỉ mắt"}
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
                             highlightbackground=CARD2, highlightcolor=GREEN,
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
        self._hover += (target - self._hover) * 0.55
        if abs(target - self._hover) < 0.03:
            self._hover = float(target)
        self._paint()
        if self._hover != target:
            self._motion_after = self.after(16, lambda: self._animate_hover(target))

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
            draw.rounded_rectangle((1, 1, width * scale - 2, height * scale - 2),
                                   radius=options["radius"] * scale, fill=fill,
                                   outline=outline if self._focused or options["highlightthickness"] else None,
                                   width=scale)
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
            seconds += self.eye_resume_state[3]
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
        x, y, work_width, work_height = self._window_work_area()
        width, height = min(840, work_width), min(650, work_height)
        self.root.geometry(f"{width}x{height}+{x + (work_width - width) // 2}"
                           f"+{y + (work_height - height) // 2}")
        self.root.minsize(min(760, work_width), min(600, work_height))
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
        style.map("TCombobox", fieldbackground=[("readonly", CARD2)],
                  foreground=[("readonly", TEXT)], selectbackground=[("readonly", SELECTED)],
                  selectforeground=[("readonly", TEXT)])
        style.configure("TProgressbar", troughcolor=CARD2, background=GREEN,
                        bordercolor=CARD2, lightcolor=GREEN, darkcolor=GREEN)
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
                           highlightbackground=bg, highlightcolor=GREEN,
                           font=("Segoe UI", 10), **options)
        button.bind("<Return>", lambda _event: button.invoke())
        if icon or not text:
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
        if not widget.winfo_exists() or not getattr(widget, "tooltip_text", ""):
            return
        tip = tk.Toplevel(self.root)
        tip.overrideredirect(True)
        tip.configure(bg=STROKE)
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
        titlebar = tk.Frame(self.root, bg=BG, height=48)
        titlebar.pack(fill="x")
        titlebar.pack_propagate(False)
        title = tk.Frame(titlebar, bg=BG, cursor="fleur")
        title.pack(side="left", fill="both", expand=True)
        tk.Label(title, image=icon_image(self.root, "clock", GREEN, 19), bg=BG).pack(
            side="left", padx=(22, 8))
        tk.Label(title, text="clocktime", bg=BG, fg=TEXT,
                 font=("Segoe UI", 11), cursor="fleur").pack(side="left")
        self.date_label = tk.Label(title, bg=BG, fg=MUTED,
                                   font=("Segoe UI", 9), cursor="fleur")
        self.date_label.pack(side="left", padx=(22, 9))
        self._bind_tooltip(self.date_label)
        self.clock_label = tk.Label(title, bg=BG, fg=TEXT, font=("Segoe UI", 10), cursor="fleur")
        self.clock_label.pack(side="left")
        for widget in (titlebar, title, *title.winfo_children()):
            widget.bind("<ButtonPress-1>", self._begin_window_drag)
            widget.bind("<B1-Motion>", self._drag_window)
            widget.bind("<Double-Button-1>", lambda _e: self._toggle_maximize())
        controls = tk.Frame(titlebar, bg=BG)
        controls.pack(side="right", fill="y", padx=(0, 9))
        for text, command in (("−", self._minimize_window), ("□", self._toggle_maximize),
                              ("×", self._hide_to_tray)):
            button = self._button(controls, text, command, quiet=True)
            button.config(width=2, padx=5, pady=3, fg=MUTED, radius=8)
            button.pack(side="left", padx=1, pady=8)
            if text == "□":
                self.maximize_button = button

        viewport = tk.Frame(self.root, bg=BG)
        viewport.pack(fill="both", expand=True)
        page_scroll = ttk.Scrollbar(viewport, orient="vertical", style="Clocktime.Vertical.TScrollbar")
        page_canvas = tk.Canvas(viewport, bg=BG, highlightthickness=0,
                                yscrollincrement=28, yscrollcommand=page_scroll.set)
        page_canvas.pack(side="left", fill="both", expand=True)
        page_scroll.config(command=page_canvas.yview)
        outer = tk.Frame(page_canvas, bg=BG, padx=24, pady=12)
        self.page = outer
        self.page_canvas = page_canvas
        page_window = page_canvas.create_window(0, 0, anchor="nw", window=outer)

        def resize_page(_event):
            page_canvas.config(scrollregion=page_canvas.bbox(page_window))
            if outer.winfo_reqheight() > page_canvas.winfo_height():
                if not page_scroll.winfo_manager():
                    page_scroll.pack(side="right", fill="y")
            elif page_scroll.winfo_manager():
                page_scroll.pack_forget()

        def scroll_page(event):
            if str(event.widget).startswith(str(page_canvas)) and page_scroll.winfo_manager():
                page_canvas.yview_scroll((-1 if event.delta > 0 else 1) *
                                        max(1, abs(event.delta) // 120), "units")
                return "break"

        def reveal_keyboard_focus(event):
            if not str(event.widget).startswith(f"{outer}.") or not page_scroll.winfo_manager():
                return
            top = event.widget.winfo_rooty() - outer.winfo_rooty()
            bottom = top + event.widget.winfo_height()
            visible_top = page_canvas.canvasy(0)
            if top < visible_top or bottom > visible_top + page_canvas.winfo_height():
                page_canvas.yview_moveto(max(0, top - 12) / max(1, outer.winfo_height()))

        outer.bind("<Configure>", resize_page)
        page_canvas.bind("<Configure>", lambda event: (
            page_canvas.itemconfigure(page_window, width=event.width), resize_page(event)))
        self.root.bind("<MouseWheel>", scroll_page, add="+")
        self.root.bind("<FocusIn>", reveal_keyboard_focus, add="+")
        toolbar = tk.Frame(outer, bg=BG)
        toolbar.pack(fill="x", pady=(0, 8))
        navigation = tk.Frame(toolbar, bg=BG)
        navigation.pack(side="left")
        self.view_buttons = {}
        for key, label in (("focus", "Tập trung"), ("activity", "Hoạt động")):
            button = self._button(navigation, label,
                                  lambda value=key: self._set_view(value), quiet=True)
            button.config(padx=13, pady=6, radius=14, font=("Segoe UI", 9))
            button.pack(side="left", padx=(0, 4))
            self.view_buttons[key] = button

        setup_row = tk.Frame(toolbar, bg=BG)
        setup_row.pack(side="right")
        self.preset = tk.StringVar(value=self.timer_preset if self.timer_preset in TIMER_PRESETS else "Tùy chỉnh")
        self.preset_display = tk.StringVar(value=self._compact_preset_text())
        self.preset.trace_add("write", lambda *_: self.preset_display.set(self._compact_preset_text()))
        self.preset_button = SoftButton(setup_row, textvariable=self.preset_display,
                                        command=self._show_preset_menu, bg=BG, fg=MUTED,
                                        padx=10, pady=5, radius=10, font=("Segoe UI", 9))
        self.preset_button.tooltip_text = "Nhịp: tập trung / nghỉ ngắn / nghỉ dài (phút)"
        self._bind_tooltip(self.preset_button)
        self.preset_button.pack(side="left")
        self.break_settings_button = self._button(setup_row, "", self._open_break_settings,
                                                   icon="settings", quiet=True)
        self.break_settings_button.tooltip_text = "Màn hình nghỉ & âm thanh"
        self.break_settings_button.config(padx=7, pady=5)
        self.break_settings_button.pack(side="left", padx=(5, 0))

        self.views = {name: tk.Frame(outer, bg=BG) for name in ("focus", "activity")}
        timer = self.views["focus"]
        self.timeline_card = timer

        self.phase_caption = tk.Label(timer, bg=BG, fg=GREEN, font=("Segoe UI", 11))
        self.phase_caption.pack(pady=(3, 0))
        timer_face = tk.Frame(timer, bg=BG)
        timer_face.pack(fill="x", padx=16)
        self.timer_canvas = tk.Canvas(timer_face, bg=BG, height=134, width=1, highlightthickness=0)
        self.timer_canvas.pack(fill="x")
        self.timer_canvas.bind("<Configure>", lambda _e: self._draw_timer_bar())
        self.timer_canvas.bind("<Enter>", lambda _e: self._set_timer_bar_hovered(True))
        self.timer_canvas.bind("<Leave>", lambda _e: self._set_timer_bar_hovered(False))
        self.next_phase_label = tk.Label(timer, bg=BG, fg=MUTED, font=("Segoe UI", 10))
        self.next_phase_label.pack(pady=(3, 10))
        self._bind_tooltip(self.next_phase_label)
        control_group = tk.Frame(timer, bg=BG)
        control_group.pack()
        self._button(control_group, "", self._reset_timer, icon="rotate", quiet=True).pack(
            side="left", padx=(0, 3))
        self._button(control_group, "", self._previous_phase, icon="back", quiet=True).pack(
            side="left", padx=(0, 11))
        self.start_button = self._button(control_group, "Bắt đầu", self._toggle_timer, True, "play")
        self.start_button.config(width=128, padx=17, pady=11, radius=22)
        self.start_button.pack(side="left")
        self._button(control_group, "", self._skip_phase, icon="skip", quiet=True).pack(
            side="left", padx=(11, 3))
        self._button(control_group, "", self._start_eye_break, icon="eye", quiet=True).pack(
            side="left", padx=(0, 0))
        self.eye_hint = tk.Label(timer, bg=BG, fg=GREEN, font=("Segoe UI", 9))

        cycle_wrap = tk.Frame(timer, bg=BG)
        cycle_wrap.pack(fill="x", pady=(16, 0))
        cycle_head = tk.Frame(cycle_wrap, bg=BG)
        cycle_head.pack(fill="x", pady=(0, 5))
        self.cycle_label = tk.Label(cycle_head, text="Chu kỳ", bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.cycle_label.pack(side="left")
        self.cycle_label.tooltip_text = "Lăn chuột để cuộn · Nhấp đúp để chuyển pha"
        self._bind_tooltip(self.cycle_label)
        plan_tools = tk.Frame(cycle_head, bg=BG)
        plan_tools.pack(side="right")
        self.remove_cycle_button = self._button(plan_tools, "−", self._remove_plan_pair, quiet=True)
        self.remove_cycle_button.config(width=2, padx=5, pady=5)
        self.remove_cycle_button.tooltip_text = "Bỏ cặp tập trung + nghỉ cuối"
        self.remove_cycle_button.pack(side="left", padx=(9, 0))
        self.add_cycle_button = self._button(plan_tools, "+", lambda: self._add_plan_blocks(("focus", "short")), quiet=True)
        self.add_cycle_button.config(width=2, padx=5, pady=5, fg=GREEN)
        self.add_cycle_button.tooltip_text = "Thêm cặp tập trung + nghỉ"
        self.add_cycle_button.pack(side="left")
        self.timeline_canvas = tk.Canvas(cycle_wrap, bg=BG, height=34, width=1,
                                         highlightthickness=0, xscrollincrement=24)
        self.timeline_canvas.pack(fill="x")
        self.timeline_scrollbar = tk.Canvas(cycle_wrap, height=10, bg=BG,
                                             highlightthickness=0, bd=0, cursor="hand2")
        self.timeline_scrollbar.pack(fill="x", pady=(3, 0))
        self.timeline_scrollbar.bind("<Configure>", lambda _e: self._draw_timeline_scrollbar())
        self.timeline_scrollbar.bind("<Button-1>", self._timeline_scrollbar_press)
        self.timeline_scrollbar.bind("<B1-Motion>", self._timeline_scrollbar_drag)
        self.timeline_scrollbar.bind("<ButtonRelease-1>", self._timeline_scrollbar_release)
        for widget in (self.timeline_canvas, self.timeline_scrollbar):
            widget.bind("<MouseWheel>", self._timeline_mousewheel)
            widget.bind("<Button-4>", lambda _e: self._timeline_mousewheel_delta(-1))
            widget.bind("<Button-5>", lambda _e: self._timeline_mousewheel_delta(1))
        self.timeline_canvas.bind("<Configure>", lambda _e: self._draw_timeline())
        summary = tk.Frame(timer, bg=BG)
        summary.pack(fill="x", pady=(5, 0))
        self.finish_summary = tk.Label(summary, bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.finish_summary.pack(side="left")
        self.plan_summary = tk.Label(summary, bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.plan_summary.pack(side="right")

        dashboard = tk.Frame(timer, bg=BG)
        dashboard.pack(fill="x", pady=(16, 0))
        self.tracking_card = dashboard
        tk.Frame(dashboard, bg=STROKE, height=1).pack(fill="x", pady=(0, 7))
        app_head = tk.Frame(dashboard, bg=BG)
        app_head.pack(fill="x")
        self.apps_expanded = True
        self.apps_disclosure = self._button(app_head, "Ứng dụng", self._toggle_apps_panel, quiet=True)
        self.apps_disclosure.config(padx=14, pady=9, radius=10, fg=MUTED)
        self.apps_disclosure.pack(side="left")
        self.target_button = self._button(app_head, "", self._select_target_app, icon="plus", quiet=True)
        self.target_button.tooltip_text = "Thêm ứng dụng theo dõi"
        self.target_button.pack(side="left", padx=(6, 0))
        tracking_group = tk.Frame(app_head, bg=BG)
        tracking_group.pack(side="right")
        self.tracker_button = self._button(tracking_group, "Theo dõi", self._toggle_tracking, icon="eye", quiet=True)
        self.tracker_button.pack(side="left")
        tk.Frame(tracking_group, bg=STROKE, width=1, height=18).pack(side="left", padx=8)
        self.app_focus_button = self._button(tracking_group, "Theo app", self._toggle_app_focus_mode, icon="target", quiet=True)
        self.app_focus_button.pack(side="left")
        self.tracked_apps_frame = tk.Frame(dashboard, bg=BG)
        self.tracked_apps_frame.pack(fill="x", pady=(5, 0))

        activity = self.views["activity"]
        stats = tk.Frame(activity, bg=BG)
        stats.pack(fill="x", pady=(20, 28))
        stats.columnconfigure((0, 1), weight=1, uniform="stats")
        self.focus_total = self._stat_tile(stats, "Tập trung hôm nay", 0)
        self.active_total = self._stat_tile(stats, "Ứng dụng hôm nay", 1)
        heat = tk.Frame(activity, bg=BG)
        heat.pack(fill="x")
        self.heat_card = heat
        heat_head = tk.Frame(heat, bg=BG)
        heat_head.pack(fill="x")
        tk.Label(heat_head, text="Hoạt động", bg=BG, fg=TEXT, font=("Segoe UI", 13)).pack(side="left")
        self.heat_range = "3 tháng"
        range_group = tk.Frame(heat_head, bg=BG)
        range_group.pack(side="right")
        self.range_buttons = {}
        for label in ("1 tuần", "1 tháng", "3 tháng"):
            button = self._button(range_group, label, lambda value=label: self._set_heat_range(value), quiet=True)
            button.config(padx=12, pady=6)
            button.pack(side="left", padx=2)
            self.range_buttons[label] = button
        self.heat_canvas = tk.Canvas(heat, bg=BG, height=189, width=1, highlightthickness=0)
        self.heat_canvas.pack(fill="x", pady=(20, 12))
        self.heat_canvas.bind("<Configure>", lambda _e: self._draw_heatmap())
        self.heat_canvas.bind("<Leave>", lambda _e: self.range_label.config(text=self.range_summary))
        actions = tk.Frame(heat, bg=BG)
        actions.pack(fill="x")
        self.range_label = tk.Label(actions, bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.range_label.pack(side="left")
        self._button(actions, "", self._export_csv, icon="download", quiet=True).pack(side="right")
        self._button(actions, "", self._clear_data, icon="trash", quiet=True).pack(side="right", padx=3)
        legend = tk.Frame(actions, bg=BG)
        legend.pack(side="right", padx=18)
        tips = ("0 phút", "1–29 phút", "30 phút–1 giờ 59 phút", "2 giờ–3 giờ 59 phút", "Từ 4 giờ")
        for shade, text in zip(GREEN_LEVELS, tips):
            mark = tk.Canvas(legend, width=10, height=10, bg=BG, highlightthickness=0)
            mark.pack(side="left", padx=2)
            mark.create_rectangle(0, 0, 10, 10, fill=shade, outline="")
            mark.tooltip_text = text
            self._bind_tooltip(mark)
        self._set_heat_range(self.heat_range)
        self._set_view("focus")
        self._tick_clock()

    def _compact_preset_text(self):
        return self._preset_display_text(self.preset.get()).split(" · ", 1)[-1] + "  ⌄"

    def _set_view(self, name):
        self._hide_tooltip()
        self._hide_phase_tip()
        for key, frame in self.views.items():
            frame.pack_forget()
            self.view_buttons[key].config(bg=CARD2 if key == name else BG,
                                           fg=TEXT if key == name else MUTED)
        self.views[name].pack(fill="both", expand=True)
        self.page_canvas.yview_moveto(0)
        if name == "activity":
            self.root.after_idle(self._draw_heatmap)
        else:
            self.root.after_idle(lambda: self._draw_timer_bar(force=True))

    def _toggle_apps_panel(self):
        self.apps_expanded = not self.apps_expanded
        if self.apps_expanded:
            self.tracked_apps_frame.pack(fill="x", pady=(5, 0))
        else:
            self.tracked_apps_frame.pack_forget()
        self._update_apps_disclosure()

    def _update_apps_disclosure(self):
        self.apps_disclosure.config(text=f"Ứng dụng · {len(self.tracked_apps)}",
                                    fg=GREEN if self.recording_app else MUTED)
        self.apps_disclosure.tooltip_text = (
            "Thu gọn danh sách ứng dụng" if self.apps_expanded else "Mở danh sách ứng dụng")

    def _stat_tile(self, parent, caption, column):
        tile = tk.Frame(parent, bg=BG, padx=18, pady=10)
        tile.grid(row=0, column=column, sticky="nsew")
        tk.Label(tile, text=caption, bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w")
        value = tk.Label(tile, text="—", bg=BG, fg=TEXT, font=("Segoe UI Light", 30))
        value.pack(anchor="w", pady=(4, 0))
        return value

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
        x, y, width, height = self._window_work_area()
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.window_maximized = True
        self.maximize_button.config(text="❐")

    def _window_work_area(self):
        if sys.platform == "win32":
            class Rect(ctypes.Structure):
                _fields_ = [(name, ctypes.c_long) for name in ("left", "top", "right", "bottom")]
            work = Rect()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0):
                return work.left, work.top, work.right - work.left, work.bottom - work.top
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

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
        self._update_timer_face(self._current_phase_progress())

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
        popup = tk.Toplevel(owner, bg=STROKE)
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
            row = SoftButton(popup, text=labels.get(value, value), anchor="w", padx=14, pady=8,
                             bg=SELECTED if value == selected else CARD2,
                             fg=TEXT, activebackground=HOVER, activeforeground=TEXT,
                             radius=10, font=("Segoe UI", 10), cursor="hand2",
                             command=lambda name=value: dismiss(name))
            row.pack(fill="x", padx=1)
            rows.append(row)
            row.bind("<Return>", lambda _event, name=value: dismiss(name))
            row.bind("<FocusIn>", lambda _event, item=row: item.config(highlightthickness=1), add="+")
            row.bind("<FocusOut>", lambda _event, item=row: item.config(highlightthickness=0), add="+")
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
        self.date_label.config(text=datetime.now().strftime("%d.%m.%Y"))
        self.date_label.tooltip_text = self._date_label()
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
        self.start_button.tooltip_text = text
        self.start_button.icon_name = icon
        state = ("Chờ app" if self.app_focus_waiting else
                 "Tạm dừng" if not self.timer_running and self.timeline_tick_base else "")
        phase = PHASE_LABELS[self.phase]
        self.phase_caption.config(text=f"{phase}  ·  {state}" if state else phase,
                                  fg=GREEN if self.phase == "focus" else "#89d3c3")
        self.remove_cycle_button.config(state="normal" if len(self.plan_blocks) > 1 else "disabled")
        self.add_cycle_button.config(state="normal" if len(self.plan_blocks) <= 62 else "disabled")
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
        if not self.timer_running or not self.gradient_items or not self.timer_canvas.winfo_viewable():
            return
        self._position_gradient_band()
        self.timeline_animation_after = self.root.after(33, self._animate_gradient_band)

    def _position_gradient_band(self):
        if not self.gradient_items or "clock" not in self.timer_items:
            return
        canvas = self.timer_canvas
        width = max(1, canvas.winfo_width() - 4)
        # The large bar is local to the active block.  Its denominator comes
        # from that block alone; the full plan length is used only by the
        # lower timeline and its end-time summary.
        cycle_progress = self._current_cycle_progress()
        filled_width = width * cycle_progress
        base_rgb = (137, 117, 238) if self.phase == "focus" else (60, 170, 147)
        elapsed = time.monotonic() - (self.gradient_started_at or time.monotonic())
        # The subtle track breath remains visible even at the very beginning,
        # without extending the true elapsed-time fill or adding a false head.
        breath = (1 + math.sin(elapsed * math.tau / 3.2)) / 2 if self.timer_running else 0
        track_rgb = tuple(round(a + b * breath) for a, b in zip((44, 47, 63), (5, 4, 9)))
        fade_width = min(36.0, filled_width * 0.18)
        peak_rgb = (223, 212, 255) if self.phase == "focus" else (185, 255, 231)
        lead = max(18.0, width * 0.20)
        tail = max(56.0, width * 0.60)
        # Anchor the loop to the track. Elapsed phase time only changes the mask.
        period = width + tail + lead
        head = -lead + (elapsed % 3.2) / 3.2 * period
        scale = 2
        strip = Image.new("RGB", (width * scale, 12 * scale), track_rgb)
        painter = ImageDraw.Draw(strip)
        slices = min(width * scale, 160)
        slice_width = filled_width / slices
        for index in range(slices if filled_width else 0):
            x1 = index * slice_width
            x2 = min(filled_width, x1 + slice_width)
            center = (x1 + x2) / 2
            weight = 0.0
            if self.timer_running:
                distance = (head - center + lead) % period - lead
                envelope = 1 + distance / lead if distance < 0 else max(0.0, 1 - distance / tail)
                weight = envelope * envelope * (3 - 2 * envelope)
            edge = min(1.0, max(0.0, (filled_width - center) / fade_width))
            edge *= edge * (3 - 2 * edge)
            color = tuple(
                round(track + (base + (peak - base) * weight - track) * edge)
                for base, peak, track in zip(base_rgb, peak_rgb, track_rgb))
            painter.rectangle((round(x1 * scale), 0, max(round(x1 * scale), round(x2 * scale) - 1),
                               12 * scale), fill=color)
        # The same cached rounded mask clips both the base and the moving band.
        rounded = Image.new("RGB", strip.size, BG)
        rounded.paste(strip, (0, 0), self.timer_strip_mask)
        frame = rounded.resize((width, 12), Image.Resampling.LANCZOS)
        if self.timer_strip_image is None:
            self.timer_strip_image = ImageTk.PhotoImage(frame, master=canvas)
            canvas.itemconfigure(self.gradient_items[0], image=self.timer_strip_image)
        else:
            self.timer_strip_image.paste(frame)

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
        phases = tuple(block["phase"] for block in self.plan_blocks)
        key = (width, self.timeline_step, self.phase, phases, durations)
        if not force and key == self.timeline_key:
            self._update_timeline_values()
            return
        canvas.delete("all")
        self.cycle_segment_items = []
        self.timeline_key = key
        segment_widths = [max(48.0, duration / 60 * 2.4) for duration in durations]
        natural_width = sum(segment_widths)
        if natural_width < width:
            segment_widths = [segment * width / natural_width for segment in segment_widths]
        content_width = max(width, sum(segment_widths))
        self.timeline_content_width = content_width
        self.timeline_segment_widths = segment_widths
        canvas.configure(scrollregion=(0, 0, content_width, 34))

        colors = {"focus": "#2d2940", "short": "#202e2c", "long": "#243832"}
        x = 0.0
        for index, duration in enumerate(durations):
            segment = segment_widths[index]
            phase = self._phase_for_step(index)
            active = index == self.timeline_step and self.phase != "eye"
            end = x + segment - 6
            tag = f"phase-{index}"
            box = canvas.create_polygon(
                x + 8, 3, end - 7, 3, end, 3, end, 10,
                end, 24, end, 31, end - 7, 31, x + 8, 31,
                x + 1, 31, x + 1, 24, x + 1, 10, x + 1, 3,
                smooth=True, splinesteps=18, fill=colors[phase],
                outline=GREEN if active and phase == "focus" else
                "#78c8b5" if active else "", width=1, tags=(tag,))
            label = canvas.create_text(
                (x + end) / 2, 17, text="", fill=TEXT if active else MUTED,
                font=("Segoe UI", 9), tags=(tag,))
            canvas.tag_bind(tag, "<Enter>", lambda event, i=index: self._hover_phase(event, i))
            canvas.tag_bind(tag, "<Leave>", lambda _event, i=index: self._unhover_phase(i))
            canvas.tag_bind(
                tag, "<Double-Button-1>",
                lambda _event, i=index: self._select_plan_block(i))
            self.cycle_segment_items.append((box, label, index, segment))
            x += segment

        self.timeline_items["playhead"] = canvas.create_line(
            0, 0, 0, 33, fill=GREEN, width=1, state="disabled", tags=("timeline-playhead",))

        self._update_timeline_values()

    def _draw_timer_bar(self, force=False):
        canvas = self.timer_canvas
        width = canvas.winfo_width()
        if width < 80 or (not force and self.timer_items and self.timer_width == width):
            return
        if self.timeline_animation_after:
            self.root.after_cancel(self.timeline_animation_after)
            self.timeline_animation_after = None
        canvas.delete("all")
        self.timer_width = width
        self.timer_items = {
            "clock": canvas.create_text(width / 2, 52, fill=TEXT,
                                        font=("Segoe UI Light", -min(100, max(72, int(width / 5.5))))),
        }
        self.timer_strip_image = None
        self.timer_strip_mask = Image.new("L", ((width - 4) * 2, 24), 0)
        ImageDraw.Draw(self.timer_strip_mask).rounded_rectangle(
            (0, 0, (width - 4) * 2 - 1, 23), radius=12, fill=255)
        self.gradient_items = [canvas.create_image(2, 115, anchor="nw", tags=("gradient",))]
        canvas.tag_raise(self.timer_items["clock"])
        self._update_timer_face(self._current_phase_progress())

    def _update_timer_face(self, progress):
        remaining = max(0, math.ceil(self.phase_seconds * (1 - progress)))
        clock = f"{remaining // 60:02}:{remaining % 60:02}"
        if self.timer_items:
            self.timer_canvas.itemconfigure(self.timer_items["clock"],
                                            text=f"{math.ceil(progress * 100)}%"
                                            if self.timer_bar_hovered else clock)
        if self.phase == "eye" and self.eye_resume_state:
            next_label = PHASE_LABELS[self.eye_resume_state[1]]
        elif self.timeline_step + 1 < len(self.plan_blocks):
            next_label = PHASE_LABELS[self.plan_blocks[self.timeline_step + 1]["phase"]]
        else:
            next_label = "Kết thúc phiên"
        self.next_phase_label.config(text=f"Tiếp theo · {next_label.lower()}" if remaining else next_label)
        self.next_phase_label.tooltip_text = f"{next_label} sau {clock}"
        if not self.timeline_animation_after and self.timer_canvas.winfo_viewable():
            self._position_gradient_band()
            if self.timer_running and self.gradient_items:
                self.timeline_animation_after = self.root.after(33, self._animate_gradient_band)
        return remaining

    def _update_timeline_values(self):
        progress = self._current_phase_progress()
        remaining = self._update_timer_face(progress)
        if not self.timeline_items:
            return
        canvas = self.timeline_canvas
        current_start = sum(segment for _box, _label, index, segment
                            in self.cycle_segment_items if index < self.timeline_step)
        current_width = next((segment for _box, _label, index, segment
                              in self.cycle_segment_items if index == self.timeline_step), 0)
        playhead_x = current_start + 2 + max(0, current_width - 9) * progress
        canvas.coords(self.timeline_items["playhead"], playhead_x, 0, playhead_x, 33)
        canvas.itemconfigure(self.timeline_items["playhead"],
                             state="hidden" if self.phase == "eye" else "disabled")
        total_seconds = sum(block["seconds"] for block in self.plan_blocks)
        self.plan_summary.config(text=f"{len(self.plan_blocks)} pha  ·  {self._format_time(total_seconds)}")
        self.finish_summary.config(
            text=f"Kết thúc {self._cycle_finish_time()}")
        self._update_tray_badge()
        for _box, label_item, index, _segment in self.cycle_segment_items:
            active = index == self.timeline_step and self.phase != "eye"
            duration = self._step_duration(index)
            if active:
                label = (f"{math.ceil(progress * 100)}%" if self.hovered_phase == index
                         else f"{remaining // 60:02}:{remaining % 60:02}")
            else:
                label = f"{max(1, round(duration / 60))}′"
            canvas.itemconfigure(label_item, text=label,
                                 fill="#ffffff" if active else "#c6c9d8",
                                 state="normal")
            canvas.tag_raise(label_item)
        self._draw_timeline_scrollbar()

    def _show_phase_tip(self, event, step):
        self._hide_phase_tip()
        tip = tk.Toplevel(self.root)
        tip.overrideredirect(True)
        tip.configure(bg=STROKE)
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
                    bg=SELECTED if selected else CARD2,
                    fg="#ffffff" if selected else MUTED,
                    activebackground="#414776",
                    highlightthickness=1 if selected else 0,
                    highlightbackground=GREEN)

        for value, label in (("compact", "Gọn"), ("large", "Lớn"),
                             ("fullscreen", "Toàn màn hình")):
            button = SoftButton(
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
            display_var = tk.StringVar(value=sound_labels.get(sound_default, "Gió chuông"))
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
            toggle = SoftButton(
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
                display_var.set(sound_labels.get(value, value))

            select = SoftButton(
                controls, textvariable=display_var, anchor="w",
                command=lambda: self._open_preset_popup(
                    select, sound_var.get(), choose_sound,
                    options=BREAK_SOUNDS, labels=sound_labels),
                relief="flat", bd=0, padx=12, pady=8, cursor="hand2",
                bg=CARD2, fg=TEXT, activebackground=HOVER,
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
        try:
            import winsound
            filename = BREAK_SOUNDS.get(sound_name, BREAK_SOUNDS["gentle"])[1]
            winsound.PlaySound(
                str(sound_directory() / filename),
                winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except (OSError, RuntimeError, ImportError):
            # Missing or unsupported audio must not fall back to a system beep.
            return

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
        if not self.apps_expanded:
            self._toggle_apps_panel()
        self._refresh_dashboard()
        return True

    def _toggle_tracking(self):
        if not self.tracked_apps:
            self._notify("Chưa có app theo dõi", "Bấm + ở mục Ứng dụng để chọn app đang mở.")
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
        self.active_total.config(text=self._format_time(self.active_seconds) if self.tracked_apps else "—")
        self._update_apps_disclosure()
        self.tracker_button.config(
            text="Theo dõi",
            image=icon_image(self.root, "eye", TEXT if self.tracking else MUTED, 16),
            bg=PRIMARY if self.tracking else CARD2,
            activebackground=PRIMARY_HOVER if self.tracking else HOVER,
            highlightbackground=GREEN if self.tracking else STROKE)
        self.tracker_button.tooltip_text = (
            "Theo dõi app đang bật · bấm để tắt" if self.tracking
            else "Theo dõi app đang tắt · bấm để bật")
        focus_button_bg = SELECTED if self.app_focus_mode else CARD2 if self.tracking else CARD
        self.app_focus_button.config(
            text="Theo app",
            image=icon_image(self.root, "target", TEXT if self.app_focus_mode else MUTED, 16),
            bg=focus_button_bg,
            activebackground=HOVER,
            highlightbackground=GREEN if self.app_focus_mode else STROKE,
            disabledforeground=MUTED,
            cursor="hand2" if self.tracking else "arrow",
            state="normal" if self.tracking else "disabled")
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
            if not self.tracked_apps:
                tk.Label(self.tracked_apps_frame, text="Chọn app bằng nút +", bg=BG,
                         fg=MUTED, font=("Segoe UI", 9), pady=12).pack(anchor="w")
            for app_name in self.tracked_apps:
                key = app_name.casefold()
                is_current = bool(self.recording_app
                                  and key == self.recording_app.casefold())
                row_bg = SELECTED if is_current else BG
                app_row = tk.Frame(
                    self.tracked_apps_frame, bg=row_bg, padx=8, pady=4,
                    highlightthickness=0)
                app_row.pack(fill="x", pady=3)
                remove = self._button(app_row, "×",
                                      lambda name=app_name: self._remove_tracked_app(name),
                                      quiet=True)
                remove.config(padx=5, pady=1, fg=MUTED)
                remove.pack(side="right", padx=(4, 0))
                remove.tooltip_text = f"Bỏ {app_name} khỏi danh sách"
                clock = tk.Label(app_row, text=self._format_app_clock(self.app_daily_totals.get(key, 0)),
                                 bg=row_bg, fg=TEXT if is_current else MUTED,
                                 font=("Consolas", 9, "bold"))
                clock.pack(side="right", padx=(6, 0))
                self.app_clock_labels[key] = clock
                tk.Label(app_row, text="●" if is_current else "○", bg=row_bg,
                         fg=GREEN if is_current else MUTED,
                         font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 5))
                name = tk.Label(app_row, text=app_name, bg=row_bg, fg=TEXT, anchor="w",
                                font=("Segoe UI", 9, "bold" if is_current else "normal"))
                name.pack(side="left", fill="x", expand=True)
                name.tooltip_text = app_name
                self._bind_tooltip(name)
            self._update_app_clocks()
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
            button.configure(bg=SELECTED if selected else BG,
                             fg=TEXT if selected else MUTED,
                             activeforeground=TEXT,
                             highlightbackground=SELECTED if selected else BG)
        height = {"1 tuần": 83, "1 tháng": 232, "3 tháng": 189}[value]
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
                                       text=str(day.day), fill="#73788b",
                                       font=("Segoe UI", 8 if compact else 9))
                    continue
                level = self._day_level(day, self.activity_totals)
                fill = GREEN_LEVELS[level]
                outline = GREEN if day == today else STROKE if not level else ""
                canvas.create_rectangle(left, top, right, bottom, fill=fill,
                                        outline=outline, width=1,
                                        tags=(f"d{day.isoformat()}",))
                text_color = "#11261c" if level == 4 else TEXT if day == today or level else MUTED
                canvas.create_text((left + right) / 2, (top + bottom) / 2,
                                   text=str(day.day), fill=text_color,
                                   font=("Segoe UI", 8 if compact else 9,
                                         "bold" if day == today else "normal"),
                                   tags=(f"d{day.isoformat()}",))
                canvas.tag_bind(f"d{day.isoformat()}", "<Enter>",
                                lambda _e, d=day: self._show_day_tip(
                                    d, self.activity_totals.get(d.isoformat(), 0) // 60))
                canvas.tag_bind(f"d{day.isoformat()}", "<Leave>",
                                lambda _e: self.range_label.config(text=self.range_summary))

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
                y1, y2 = 30, 72
                level = self._day_level(day, self.activity_totals)
                canvas.create_rectangle(x1 + 4, y1, x1 + slot - 4, y2,
                                        fill=GREEN_LEVELS[level],
                                        outline=GREEN if day == today else STROKE if not level else "",
                                        width=1,
                                        tags=(f"d{day.isoformat()}",))
                canvas.create_text(x1 + slot / 2, (y1 + y2) / 2, text=self._format_time(
                    self.activity_totals.get(day.isoformat(), 0)),
                    fill="#11261c" if level == 4 else TEXT if day == today or level else MUTED,
                    font=("Segoe UI", 9, "bold" if day == today else "normal"),
                    tags=(f"d{day.isoformat()}",))
                canvas.tag_bind(f"d{day.isoformat()}", "<Enter>",
                                lambda _e, d=day: self._show_day_tip(
                                    d, self.activity_totals.get(d.isoformat(), 0) // 60))
                canvas.tag_bind(f"d{day.isoformat()}", "<Leave>",
                                lambda _e: self.range_label.config(text=self.range_summary))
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
