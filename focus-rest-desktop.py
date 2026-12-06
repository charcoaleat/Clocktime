"""Focus & Nghỉ mắt — local Windows desktop focus timer and activity dashboard.

The optional activity tracker stores only foreground process names and aggregate
seconds. It never captures window titles, typed text, screenshots, or click data.
"""
from __future__ import annotations

import csv
import ctypes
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
BG = "#0d1522"
CARD = "#172337"
CARD2 = "#101b2d"
TEXT = "#edf4fb"
MUTED = "#9aabc0"
GREEN = "#53d69a"
GREEN_LEVELS = ("#26374a", "#164d3a", "#1b7651", "#29a96b", "#72e5a9")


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
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Focus & Nghỉ mắt")
        self.root.geometry("1050x790")
        self.root.minsize(820, 680)
        self.root.configure(bg=BG)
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
        saved_target = self.db.execute("SELECT value FROM settings WHERE key='tracked_app'").fetchone()
        self.tracked_app = saved_target[0] if saved_target else None
        self.last_foreground_app = None
        self.tracking = False  # Never silently resume system-wide monitoring.
        self.phase = "focus"
        self.phase_seconds = 50 * 60
        self.remaining = self.phase_seconds
        self.timer_running = False
        self.timer_after = None
        self.timeline_animation_after = None
        self.timeline_tick_base = 0.0
        self.timeline_tick_started_at = None
        self.tracker_after = None
        self.last_sample = time.monotonic()
        self.focus_started = None
        self.focus_elapsed = 0
        self.eye_reminded = False
        self.focus_count_today = self._focus_count_today()
        self.timeline_step = (self.focus_count_today % 4) * 2
        self._style()
        self._build()
        self._render_timer()
        self._refresh_dashboard()
        self._tracker_tick()
        self.root.protocol("WM_DELETE_WINDOW", self._close)

    def _style(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=CARD2, background=CARD2,
                        foreground=TEXT, arrowcolor=GREEN)
        style.configure("TProgressbar", troughcolor=CARD2, background=GREEN,
                        bordercolor=CARD2, lightcolor=GREEN, darkcolor=GREEN)

    def _label(self, parent, text, size=10, color=TEXT, weight="normal"):
        return tk.Label(parent, text=text, bg=parent.cget("bg"), fg=color,
                        font=("Segoe UI", size, weight), anchor="w")

    def _button(self, parent, text, command, primary=False):
        return tk.Button(parent, text=text, command=command, relief="flat",
                         bd=0, padx=14, pady=9, cursor="hand2",
                         bg=GREEN if primary else "#293950",
                         fg="#082116" if primary else TEXT,
                         activebackground="#7be8b2" if primary else "#3a506e",
                         activeforeground=TEXT if not primary else "#082116",
                         font=("Segoe UI", 10, "bold"))

    def _card(self, parent, padx=18, pady=16):
        return tk.Frame(parent, bg=CARD, padx=padx, pady=pady,
                        highlightthickness=1, highlightbackground="#293950")

    def _build(self):
        outer = tk.Frame(self.root, bg=BG, padx=22, pady=18)
        outer.pack(fill="both", expand=True)
        header = tk.Frame(outer, bg=BG)
        header.pack(fill="x")
        tk.Label(header, text="Focus & Nghỉ mắt", bg=BG, fg=TEXT,
                 font=("Segoe UI", 23, "bold")).pack(anchor="w")
        tk.Label(header, text="Tập trung có nhịp · nghỉ mắt · nhìn lại hoạt động theo ngày",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w", pady=(3, 12))

        timeline = self._card(outer, padx=16, pady=13)
        timeline.pack(fill="x", pady=(0, 14))
        timeline_head = tk.Frame(timeline, bg=CARD)
        timeline_head.pack(fill="x")
        tk.Label(timeline_head, text="NHỊP LÀM VIỆC", bg=CARD, fg=TEXT,
                 font=("Segoe UI", 11, "bold")).pack(side="left")
        self.timeline_state = tk.Label(timeline_head, text="Sẵn sàng", bg=CARD, fg=GREEN,
                                       font=("Segoe UI", 10, "bold"))
        self.timeline_state.pack(side="right")
        self.timeline_next = tk.Label(
            timeline,
            text="Mốc kế tiếp · còn 50:00 đến giờ nghỉ mắt",
            bg="#20334a",
            fg="#d8e7f5",
            padx=10,
            pady=6,
            anchor="w",
            font=("Segoe UI", 10, "bold"),
        )
        self.timeline_next.pack(fill="x", pady=(7, 0))
        self.timeline_canvas = tk.Canvas(timeline, bg=CARD, height=83, highlightthickness=0)
        self.timeline_canvas.pack(fill="x", pady=(5, 0))
        self.timeline_canvas.bind("<Configure>", lambda _event: self._draw_timeline())

        main = tk.Frame(outer, bg=BG)
        main.pack(fill="x")
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, weight=1)
        timer = self._card(main)
        timer.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        today = self._card(main)
        today.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        self.phase_label = tk.Label(timer, text="TẬP TRUNG", bg=CARD, fg=GREEN,
                                    font=("Segoe UI", 10, "bold"))
        self.phase_label.pack(anchor="center", pady=(0, 3))
        self.clock_label = tk.Label(timer, text="50:00", bg=CARD, fg=TEXT,
                                    font=("Segoe UI", 40, "bold"))
        self.clock_label.pack(anchor="center")
        controls = tk.Frame(timer, bg=CARD)
        controls.pack(pady=(8, 10))
        self.start_button = self._button(controls, "Bắt đầu", self._toggle_timer, True)
        self.start_button.pack(side="left", padx=4)
        self._button(controls, "Đặt lại", self._reset_timer).pack(side="left", padx=4)
        self._button(controls, "Chuyển pha", self._skip_phase).pack(side="left", padx=4)
        picks = tk.Frame(timer, bg=CARD)
        picks.pack(pady=(0, 8))
        self.preset = ttk.Combobox(picks, state="readonly", width=32,
                                   values=("Tập trung · 50 phút", "Nghỉ mắt · 10 phút",
                                           "Nghỉ dài · 30 phút", "Nghỉ mắt · 20 giây"))
        self.preset.current(0)
        self.preset.pack()
        self.preset.bind("<<ComboboxSelected>>", self._choose_phase)
        self.eye_hint = tk.Label(timer, text="Cứ 20 phút, nhìn xa khoảng 6 m trong 20 giây.",
                                 bg="#20334a", fg="#d8e7f5", wraplength=420,
                                 justify="left", padx=12, pady=9, font=("Segoe UI", 9))
        self.eye_hint.pack(fill="x", pady=(4, 0))

        tk.Label(today, text="HÔM NAY", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w")
        stats = tk.Frame(today, bg=CARD)
        stats.pack(fill="x", pady=(10, 12))
        for i, (title, field) in enumerate((("Giờ app mục tiêu", "active_total"),
                                             ("Focus timer", "focus_total"),
                                             ("App đã chọn", "apps_count"))):
            cell = tk.Frame(stats, bg=CARD2, padx=10, pady=9)
            cell.grid(row=0, column=i, sticky="nsew", padx=3)
            stats.columnconfigure(i, weight=1)
            tk.Label(cell, text=title, bg=CARD2, fg=MUTED,
                     font=("Segoe UI", 8)).pack(anchor="w")
            value = tk.Label(cell, text="0", bg=CARD2, fg=TEXT,
                             font=("Segoe UI", 16, "bold"))
            value.pack(anchor="w", pady=(3, 0))
            setattr(self, field, value)
        self.goal_label = tk.Label(today, text="Mục tiêu ngày: 4 giờ hoạt động", bg=CARD,
                                   fg=MUTED, font=("Segoe UI", 9))
        self.goal_label.pack(anchor="w", pady=(0, 4))
        self.progress = ttk.Progressbar(today, maximum=240, value=0)
        self.progress.pack(fill="x", pady=(0, 10))
        self.day_apps = tk.Frame(today, bg=CARD)
        self.day_apps.pack(fill="both", expand=True)

        tracker = self._card(outer, padx=14, pady=11)
        tracker.pack(fill="x", pady=(14, 0))
        tr_top = tk.Frame(tracker, bg=CARD)
        tr_top.pack(fill="x")
        self.tracker_button = self._button(tr_top, "Bật theo dõi app", self._toggle_tracking, True)
        self.tracker_button.pack(side="left")
        self.tracker_status = tk.Label(tr_top, text="Đang tắt", bg=CARD, fg=MUTED,
                                       font=("Segoe UI", 10, "bold"))
        self.tracker_status.pack(side="left", padx=12)
        self.target_button = self._button(tr_top, "Chọn app vừa dùng", self._select_target_app)
        self.target_button.pack(side="right")
        self.target_label = tk.Label(tracker, text="App mục tiêu: chưa chọn", bg=CARD,
                                     fg=TEXT, font=("Segoe UI", 9, "bold"))
        self.target_label.pack(anchor="w", pady=(9, 0))
        tk.Label(tracker,
                 text="Để chọn: mở app muốn theo dõi, dùng app ít nhất 5 giây, quay lại đây và bấm “Chọn app vừa dùng”. App sẽ hiện tên để bạn xác nhận. Chỉ cộng giờ khi đúng app mục tiêu ở trước mặt và có thao tác chuột/phím trong 75 giây gần nhất; app khác không tính. Chỉ ghi thời gian sau khi bật theo dõi.",
                 bg=CARD, fg=MUTED, justify="left", wraplength=970,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(8, 0))

        heat = self._card(outer, padx=16, pady=12)
        heat.pack(fill="x", pady=(14, 0))
        heat_head = tk.Frame(heat, bg=CARD)
        heat_head.pack(fill="x")
        tk.Label(heat_head, text="Hoạt động · 6 tháng qua", bg=CARD, fg=TEXT,
                 font=("Segoe UI", 13, "bold")).pack(side="left")
        tk.Label(heat_head, text="Tổng hoạt động theo ngày", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="right")
        self.heat_canvas = tk.Canvas(heat, bg=CARD, height=150, highlightthickness=0)
        self.heat_canvas.pack(fill="x", pady=(7, 0))
        foot = tk.Frame(heat, bg=CARD)
        foot.pack(fill="x", pady=(3, 0))
        self.range_label = tk.Label(foot, text="Tuần: 0h · Tháng: 0h", bg=CARD, fg=MUTED,
                                    font=("Segoe UI", 9))
        self.range_label.pack(side="left")
        actions = tk.Frame(foot, bg=CARD)
        actions.pack(side="right")
        self._button(actions, "Xuất CSV", self._export_csv).pack(side="left", padx=3)
        self._button(actions, "Xóa dữ liệu", self._clear_data).pack(side="left", padx=3)
        self._draw_heatmap()

    def _focus_count_today(self):
        return self.db.execute("SELECT COUNT(*) FROM focus_sessions WHERE day=? AND completed=1",
                               (date.today().isoformat(),)).fetchone()[0]

    def _format_time(self, seconds: int) -> str:
        seconds = max(0, int(seconds))
        return f"{seconds // 3600}h {seconds % 3600 // 60:02}m"

    def _render_timer(self):
        self.clock_label.config(text=f"{self.remaining // 60:02}:{self.remaining % 60:02}")
        self.phase_label.config(text={"focus": "TẬP TRUNG", "short": "NGHỈ MẮT",
                                      "long": "NGHỈ DÀI", "eye": "NGHỈ MẮT 20 GIÂY"}[self.phase])
        self.phase_label.config(fg=GREEN if self.phase == "focus" else "#8bc6ff")
        self.start_button.config(text="Tạm dừng" if self.timer_running else "Bắt đầu")
        self._update_timeline_text()
        self._draw_timeline()

    def _update_timeline_text(self):
        progress = self._current_phase_progress()
        elapsed = int(progress * self.phase_seconds)
        remaining = max(0, math.ceil(self.phase_seconds - progress * self.phase_seconds))
        self.timeline_state.config(
            text=f"{'ĐANG CHẠY · ' if self.timer_running else ''}"
                 f"{self.phase_label.cget('text')} · đã {elapsed // 60:02}:{elapsed % 60:02}"
                 f" · còn {remaining // 60:02}:{remaining % 60:02}"
        )
        if self.phase == "focus":
            next_label = "giờ nghỉ dài" if self.timeline_step == 6 else "giờ nghỉ mắt"
        elif self.phase == "short":
            next_label = "bắt đầu tập trung"
        elif self.phase == "long":
            next_label = "bắt đầu tập trung"
        else:
            next_label = "tiếp tục tập trung"
        self.timeline_next.config(
            text=f"Mốc kế tiếp · còn {remaining // 60:02}:{remaining % 60:02} đến {next_label}"
        )

    def _current_phase_progress(self) -> float:
        elapsed = self.timeline_tick_base
        if self.timer_running and self.timeline_tick_started_at is not None:
            elapsed += time.monotonic() - self.timeline_tick_started_at
        return min(1.0, max(0.0, elapsed / max(1, self.phase_seconds)))

    def _animate_timeline(self):
        if not self.timer_running:
            return
        self._update_timeline_text()
        self._draw_timeline()
        self.timeline_animation_after = self.root.after(100, self._animate_timeline)

    def _phase_for_step(self, step: int) -> str:
        if step == 7:
            return "long"
        return "focus" if step % 2 == 0 else "short"

    def _draw_timeline(self):
        canvas = getattr(self, "timeline_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return
        canvas.delete("all")
        width = max(600, canvas.winfo_width())
        left, right = 8, width - 8
        usable = right - left
        durations = [3000, 600, 3000, 600, 3000, 600, 3000, 1800]
        total = sum(durations)
        widths = [usable * duration / total for duration in durations]
        # Give the short breaks enough room for their duration labels while keeping
        # the longer focus blocks visibly wider, as on a proportional timeline.
        short_min = min(48, usable / 12)
        extra = 0
        for index in (1, 3, 5):
            if widths[index] < short_min:
                extra += short_min - widths[index]
                widths[index] = short_min
        focus_total = sum(widths[index] for index in (0, 2, 4, 6))
        if focus_total:
            for index in (0, 2, 4, 6):
                widths[index] -= extra * widths[index] / focus_total

        colors = {
            "focus": ("#194637", "#56d79a"),
            "short": ("#233c59", "#69b7f5"),
            "long": ("#38405d", "#b4a5ff"),
        }
        active_phase = "short" if self.phase == "eye" else self.phase
        labels = ("TẬP TRUNG 50m", "10m", "TẬP TRUNG 50m", "10m",
                  "TẬP TRUNG 50m", "10m", "TẬP TRUNG 50m", "NGHỈ DÀI 30m")
        x = left
        positions = []
        bar_top, bar_bottom = 29, 62
        for index, segment_width in enumerate(widths):
            phase = self._phase_for_step(index)
            fill = colors[phase][0]
            if index < self.timeline_step:
                fill = colors[phase][1]
            x2 = x + segment_width - 2
            canvas.create_rectangle(x, bar_top, x2, bar_bottom, fill=fill, outline="")
            positions.append((x, x2))
            x += segment_width

        current_start, current_end = positions[self.timeline_step]
        elapsed_ratio = self._current_phase_progress()
        marker_x = current_start + (current_end - current_start) * elapsed_ratio
        if self.timer_running and elapsed_ratio > 0:
            canvas.create_rectangle(current_start + 1, bar_top + 1,
                                    max(current_start + 1, marker_x), bar_bottom - 1,
                                    fill=colors[active_phase][1], outline="")

        for index, (x1, x2) in enumerate(positions):
            phase = self._phase_for_step(index)
            segment_width = x2 - x1
            text_color = "#092116" if index < self.timeline_step else TEXT
            label = labels[index]
            if segment_width < 82 and phase == "short":
                label = "10m"
            elif segment_width < 90 and phase == "focus":
                label = "FOCUS"
            elif segment_width < 100 and phase == "long":
                label = "30m"
            canvas.create_text((x1 + x2) / 2, (bar_top + bar_bottom) / 2,
                               text=label, fill=text_color,
                               font=("Segoe UI", 8 if phase != "focus" else 9, "bold"),
                               anchor="center")
            if index % 2 == 0:
                round_no = index // 2 + 1
                canvas.create_text((x1 + x2) / 2, 74, text=f"LƯỢT {round_no}",
                                   fill=MUTED, font=("Segoe UI", 7, "bold"))
            elif index == 7:
                canvas.create_text((x1 + x2) / 2, 74, text="NGHỈ DÀI",
                                   fill=MUTED, font=("Segoe UI", 7, "bold"))

        playhead_fill = "#f8fbff" if self.timer_running else CARD
        playhead_outline = colors[active_phase][1]
        if self.timer_running:
            canvas.create_line(marker_x, 18, marker_x, bar_bottom + 3,
                               fill=playhead_outline, width=2)
        else:
            canvas.create_line(current_start, 18, current_start, bar_bottom + 3,
                               fill=playhead_outline, width=2)
        canvas.create_oval(marker_x - 7, 37, marker_x + 7, 51,
                           fill=playhead_fill, outline=playhead_outline, width=3)

    def _choose_phase(self, _event=None):
        selection = self.preset.current()
        old_phase = self.phase
        new_phase = ("focus", "short", "long", "eye")[selection]
        if self.timer_running:
            self.timer_running = False
            if old_phase == "focus":
                self._save_focus_segment(False)
            if self.timer_after:
                self.root.after_cancel(self.timer_after)
                self.timer_after = None
            if self.timeline_animation_after:
                self.root.after_cancel(self.timeline_animation_after)
                self.timeline_animation_after = None
        if new_phase == "long":
            self.timeline_step = 7
        elif new_phase == "focus" and old_phase != "focus":
            self.timeline_step = (self.timeline_step + 1) % 8
        elif new_phase in ("short", "eye") and old_phase == "focus":
            self.timeline_step = (self.timeline_step + 1) % 8
        elif new_phase in ("short", "eye") and old_phase == "long":
            self.timeline_step = 1
        self.phase = new_phase
        self.phase_seconds = (50 * 60, 10 * 60, 30 * 60, 20)[selection]
        self.remaining = self.phase_seconds
        self.timeline_tick_base = 0.0
        self.timeline_tick_started_at = None
        self._render_timer()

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
        self.timer_running = True
        if self.phase == "focus" and self.focus_started is None:
            self.focus_started = datetime.now()
            self.focus_elapsed = 0
            self.eye_reminded = False
        self.timeline_tick_started_at = time.monotonic()
        self._render_timer()
        self.timer_after = self.root.after(1000, self._timer_tick)
        self.timeline_animation_after = self.root.after(100, self._animate_timeline)

    def _timer_tick(self):
        if not self.timer_running:
            return
        self.remaining -= 1
        self.timeline_tick_base = self.phase_seconds - self.remaining
        self.timeline_tick_started_at = time.monotonic()
        if self.phase == "focus":
            self.focus_elapsed += 1
            if self.focus_elapsed >= 20 * 60 and self.focus_elapsed % (20 * 60) == 0:
                self.eye_hint.config(text="Đến lúc nghỉ mắt: nhìn xa khoảng 6 m trong 20 giây.")
                self.root.bell()
            if self.focus_elapsed >= 20 * 60 and self.focus_elapsed < 20 * 60 + 2:
                self.eye_reminded = True
        if self.remaining <= 0:
            self.timeline_tick_base = float(self.phase_seconds)
            self.timeline_tick_started_at = None
            self._complete_phase()
            return
        self._render_timer()
        self.timer_after = self.root.after(1000, self._timer_tick)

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
        self.timer_running = False
        if old == "focus":
            self._save_focus_segment(True)
            self.focus_count_today = self._focus_count_today()
            self.eye_hint.config(text="Phiên tập trung xong — nghỉ, đứng dậy và nhìn xa một chút.")
        self.timeline_step = (self.timeline_step + 1) % 8
        self.phase = self._phase_for_step(self.timeline_step)
        self.phase_seconds = {"focus": 50 * 60, "short": 10 * 60, "long": 30 * 60}[self.phase]
        self.preset.current({"focus": 0, "short": 1, "long": 2}[self.phase])
        self.remaining = self.phase_seconds
        self.timeline_tick_base = 0.0
        self.timeline_tick_started_at = None
        self.timeline_animation_after = None
        self.root.bell()
        self._render_timer()
        self._refresh_dashboard()

    def _reset_timer(self):
        self.timer_running = False
        if self.phase == "focus":
            self._save_focus_segment(False)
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
        if self.phase == "focus":
            self._save_focus_segment(False)
        self.timer_running = False
        if self.timer_after:
            self.root.after_cancel(self.timer_after)
            self.timer_after = None
        if self.timeline_animation_after:
            self.root.after_cancel(self.timeline_animation_after)
            self.timeline_animation_after = None
        self.timeline_step = (self.timeline_step + 1) % 8
        self.phase = self._phase_for_step(self.timeline_step)
        self.phase_seconds = {"focus": 50 * 60, "short": 10 * 60, "long": 30 * 60}[self.phase]
        self.remaining = self.phase_seconds
        self.timeline_tick_base = 0.0
        self.timeline_tick_started_at = None
        self.preset.current({"focus": 0, "short": 1, "long": 2}[self.phase])
        self._render_timer()

    def _select_target_app(self):
        if not self.last_foreground_app:
            messagebox.showinfo(
                "Chưa nhận diện được app",
                "Mở app bạn muốn theo dõi, để app đó ở trước mặt ít nhất 5 giây, "
                "rồi quay lại đây và chọn lại.",
            )
            return
        if not messagebox.askyesno(
            "Xác nhận app mục tiêu",
            f"Chỉ theo dõi và cộng giờ cho app này?\n\n{self.last_foreground_app}",
        ):
            return
        self.tracking = False
        self.tracked_app = self.last_foreground_app
        self.db.execute(
            "INSERT INTO settings(key,value) VALUES('tracked_app',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (self.tracked_app,),
        )
        self.db.commit()
        self.tracker_button.config(text="Bật theo dõi app")
        self.tracker_status.config(text="Đang tắt", fg=MUTED)
        self.target_label.config(text=f"App mục tiêu: {self.tracked_app}")
        self._refresh_dashboard()

    def _toggle_tracking(self):
        if not self.tracking and not self.tracked_app:
            messagebox.showinfo("Chọn app trước", "Hãy chọn app mục tiêu rồi mới bật theo dõi.")
            return
        self.tracking = not self.tracking
        self.last_sample = time.monotonic()
        self.tracker_button.config(text="Tắt theo dõi app" if self.tracking else "Bật theo dõi app")
        self.tracker_status.config(text="Đang theo dõi" if self.tracking else "Đang tắt",
                                   fg=GREEN if self.tracking else MUTED)
        self._refresh_dashboard()

    def _tracker_tick(self):
        now = time.monotonic()
        elapsed = min(15, max(0, round(now - self.last_sample)))
        self.last_sample = now
        app = get_foreground_app()
        if app:
            self.last_foreground_app = app
        if (self.tracking and self.tracked_app and app
                and app.casefold() == self.tracked_app.casefold()
                and elapsed and idle_seconds() < 75):
            self.db.execute("""INSERT INTO target_activity(day,app,seconds) VALUES(?,?,?)
                    ON CONFLICT(day,app) DO UPDATE SET seconds=seconds+excluded.seconds""",
                            (date.today().isoformat(), self.tracked_app, elapsed))
            self.db.commit()
            self._refresh_dashboard()
        self.tracker_after = self.root.after(5000, self._tracker_tick)

    def _active_for_day(self, day: str) -> int:
        if not self.tracked_app:
            return 0
        return self.db.execute(
            "SELECT COALESCE(SUM(seconds),0) FROM target_activity WHERE day=? AND app=?",
            (day, self.tracked_app),
        ).fetchone()[0]

    def _refresh_dashboard(self):
        today = date.today().isoformat()
        active = self._active_for_day(today)
        focus = self.db.execute("SELECT COALESCE(SUM(seconds),0) FROM focus_sessions WHERE day=?",
                                (today,)).fetchone()[0]
        apps = self.db.execute(
            "SELECT app,seconds FROM target_activity WHERE day=? AND app=?",
            (today, self.tracked_app),
        ).fetchall() if self.tracked_app else []
        self.active_total.config(text=self._format_time(active))
        self.focus_total.config(text=self._format_time(focus))
        self.apps_count.config(text="1" if self.tracked_app else "0")
        self.target_label.config(text=f"App mục tiêu: {self.tracked_app or 'chưa chọn'}")
        self.progress.configure(value=min(240, active / 60))
        for child in self.day_apps.winfo_children():
            child.destroy()
        tk.Label(self.day_apps, text="Thời gian của app mục tiêu hôm nay", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(0, 4))
        if not apps:
            no_data = ("Chưa có dữ liệu — bật theo dõi để ghi giờ cho app này."
                       if self.tracked_app else "Chọn một app mục tiêu để bắt đầu ghi giờ.")
            tk.Label(self.day_apps, text=no_data,
                     bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w")
        for app, seconds in apps:
            line = tk.Frame(self.day_apps, bg=CARD)
            line.pack(fill="x", pady=1)
            tk.Label(line, text=app, bg=CARD, fg=TEXT, font=("Segoe UI", 9)).pack(side="left")
            tk.Label(line, text=self._format_time(seconds), bg=CARD, fg=MUTED,
                     font=("Segoe UI", 9)).pack(side="right")
        self._draw_heatmap()

    def _draw_heatmap(self):
        if not hasattr(self, "heat_canvas"):
            return
        canvas = self.heat_canvas
        canvas.delete("all")
        end = date.today()
        start = end - timedelta(days=181)
        start -= timedelta(days=start.weekday())
        days = []
        current = start
        while current <= end:
            days.append(current)
            current += timedelta(days=1)
        totals = {}
        if self.tracked_app:
            totals = {day: seconds for day, seconds in self.db.execute(
                "SELECT day, SUM(seconds) FROM target_activity "
                "WHERE day>=? AND app=? GROUP BY day",
                (start.isoformat(), self.tracked_app),
            ).fetchall()}
        cell, gap, left, top = 12, 4, 28, 22
        canvas.create_text(0, 0, anchor="nw", text="", fill=MUTED)
        for row, label in enumerate(("Mon", "Wed", "Fri")):
            canvas.create_text(0, top + row * (cell + gap) + cell / 2,
                               anchor="w", text=label, fill=MUTED, font=("Segoe UI", 7))
        last_month = None
        for day in days:
            col = (day - start).days // 7
            row = day.weekday()
            x = left + col * (cell + gap)
            y = top + row * (cell + gap)
            minutes = totals.get(day.isoformat(), 0) // 60
            level = 0 if minutes == 0 else 1 if minutes < 30 else 2 if minutes < 120 else 3 if minutes < 240 else 4
            canvas.create_rectangle(x, y, x + cell, y + cell, fill=GREEN_LEVELS[level],
                                    outline="", tags=(f"d{day.isoformat()}",))
            canvas.tag_bind(f"d{day.isoformat()}", "<Enter>",
                            lambda _e, d=day, m=minutes: self._show_day_tip(d, m))
            if day.month != last_month and day.day <= 7:
                canvas.create_text(x, 4, anchor="nw", text=day.strftime("%b"),
                                   fill=MUTED, font=("Segoe UI", 8))
                last_month = day.month
        legend_x = 650
        canvas.create_text(legend_x - 43, 137, anchor="w", text="Ít", fill=MUTED,
                           font=("Segoe UI", 8))
        for i, color in enumerate(GREEN_LEVELS):
            x = legend_x + i * (cell + 3)
            canvas.create_rectangle(x, 131, x + cell, 143, fill=color, outline="")
        canvas.create_text(legend_x + 5 * (cell + 3) + 2, 137, anchor="w", text="Nhiều",
                           fill=MUTED, font=("Segoe UI", 8))
        week_start = end - timedelta(days=end.weekday())
        month_start = end.replace(day=1)
        week_total = 0
        month_total = 0
        if self.tracked_app:
            week_total = self.db.execute(
                "SELECT COALESCE(SUM(seconds),0) FROM target_activity "
                "WHERE day BETWEEN ? AND ? AND app=?",
                (week_start.isoformat(), end.isoformat(), self.tracked_app),
            ).fetchone()[0]
            month_total = self.db.execute(
                "SELECT COALESCE(SUM(seconds),0) FROM target_activity "
                "WHERE day BETWEEN ? AND ? AND app=?",
                (month_start.isoformat(), end.isoformat(), self.tracked_app),
            ).fetchone()[0]
        self.range_label.config(text=f"Tuần này: {self._format_time(week_total)}  ·  Tháng này: {self._format_time(month_total)}")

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
            self.tracked_app = None
            self.tracker_button.config(text="Bật theo dõi app")
            self.tracker_status.config(text="Đang tắt", fg=MUTED)
            self.target_label.config(text="App mục tiêu: chưa chọn")
            self._refresh_dashboard()

    def _close(self):
        self.tracking = False
        self.timer_running = False
        if self.timer_after:
            self.root.after_cancel(self.timer_after)
        if self.tracker_after:
            self.root.after_cancel(self.tracker_after)
        self.db.close()
        self.root.destroy()


if __name__ == "__main__":
    if sys.platform != "win32":
        print("Theo dõi app đang dùng hiện cần Windows.")
    app_root = tk.Tk()
    app = FocusApp(app_root)
    app_root.mainloop()
