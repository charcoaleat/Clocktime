"""Compact native Tk analytics views for saved and in-progress sessions."""
import math
import tkinter as tk
from datetime import date, timedelta

from PIL import ImageTk
from activity_analytics import load_summary
from localization import tr, weekday_labels
from ui_theme import (APP_SURFACE, APP_USAGE, BG, CARD as PANEL, CARD2, FOCUS,
                      INSET, INTERRUPTION, MUTED, REST, SELECTED,
                      STROKE as GRID, TEXT, chart_area, chart_curve, shade)

COLORS = {"app": APP_USAGE, "focus": FOCUS, "rest": REST}
CARD_ACCENTS = (FOCUS, INTERRUPTION, REST)
LABELS = {"app": "Ứng dụng", "focus": "Tập trung", "rest": "Nghỉ"}
PLOT_TOP, PLOT_BOTTOM = 16, 150


class ActivityDashboard(tk.Frame):
    def __init__(self, parent, owner, state=None):
        super().__init__(parent, bg=BG)
        self.owner = owner
        self.span, self.offset = 7, 0
        self.view = "trend"
        self.visible_metrics = set(LABELS)
        self.summary = self.previous = None
        self.daily_selection = None
        if state is not None:
            self.span, self.offset, self.view, self.visible_metrics, self.daily_selection = state
        self.trend_plot = None
        self.plot_top, self.plot_bottom = PLOT_TOP, PLOT_BOTTOM
        self._plot_preferred_height = 184
        self._plot_height_limit = None
        self.hover_day = None
        self.chart_points = []
        self._redraw_after = None
        controls = tk.Frame(self, bg=BG)
        controls.pack(fill="x", pady=(0, 8))
        owner._button(controls, "‹", lambda: self.shift(1), quiet=True).pack(side="left")
        self.period = tk.Label(controls, bg=BG, fg=TEXT, font=("Segoe UI", 9, "bold"))
        self.period.pack(side="left", padx=8)
        self.next = owner._button(controls, "›", lambda: self.shift(-1), quiet=True)
        self.next.pack(side="left")
        self.range_controls = tk.Frame(controls, bg=BG)
        self.range_controls.pack(side="right")
        self.today_button = owner._button(controls, tr("Hiện tại"),
                                          lambda: self.change_range(self.span), quiet=True)
        self.span_buttons = {}
        self.span_indicators = {}
        for days in (90, 30, 7):
            option = tk.Frame(self.range_controls, bg=BG)
            option.pack(side="right", padx=(4, 0))
            label = tk.Label(option, text=tr("{days} ngày", days=days), bg=BG,
                             fg=MUTED, font=("Segoe UI", 8), padx=9, pady=6,
                             cursor="hand2")
            label.pack()
            indicator = tk.Frame(option, bg=BG, height=2)
            indicator.pack(fill="x")
            label.bind("<Button-1>", lambda _event, value=days: self.change_range(value))
            label.bind("<Enter>", lambda _event, value=days: self._range_hover(value, True))
            label.bind("<Leave>", lambda _event, value=days: self._range_hover(value, False))
            self.span_buttons[days] = label
            self.span_indicators[days] = indicator
        cards = owner._card(self, padx=0, pady=0)
        cards.pack(fill="x", pady=(0, 10))
        self.cards = []
        for index, title in enumerate((tr("Tập trung"), tr("Gián đoạn"), tr("Ngày hoạt động"))):
            cards.columnconfigure(index, weight=1, uniform="analytics")
            card = tk.Frame(cards, bg=PANEL, padx=14, pady=10)
            card.grid(row=0, column=index, sticky="nsew")
            if index > 0:
                tk.Frame(cards, bg=GRID, width=1).grid(row=0, column=index, sticky="nsw", pady=12)
            tk.Label(card, text=title, bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w")
            value = tk.Label(card, text="—", bg=PANEL, fg=TEXT, font=("Segoe UI", 19, "bold"))
            value.pack(anchor="w", pady=2)
            detail = tk.Label(card, bg=PANEL, fg=CARD_ACCENTS[index], font=("Segoe UI", 9))
            detail.pack(anchor="w")
            if index == 1:
                owner._bind_tooltip(detail)
            elif index == 2:
                detail.tooltip_text = tr("Ngày hoạt động có ghi nhận thời gian tập trung hoặc giờ dùng ứng dụng.")
                owner._bind_tooltip(detail)
            self.cards.append((value, detail))
        self.chart_panel = tk.Frame(self, bg=PANEL, padx=12, pady=9,
                                    highlightthickness=1, highlightbackground=GRID)
        self.chart_panel.pack(fill="x", pady=(1, 0))
        panel_head = tk.Frame(self.chart_panel, bg=PANEL)
        panel_head.pack(fill="x", pady=(0, 7))
        tabs = tk.Frame(panel_head, bg=INSET, padx=3, pady=2)
        tabs.pack(side="left")
        self.tabs = {}
        for name, label in (("trend", "Xu hướng"), ("apps", "Ứng dụng"), ("rhythm", "Nhịp")):
            button = owner._button(tabs, tr(label), lambda value=name: self.change_view(value), quiet=True)
            button.config(font=("Segoe UI", 9), padx=10, pady=5, radius=8)
            button.pack(side="left", padx=1)
            self.tabs[name] = button
        self.options = tk.Frame(panel_head, bg=PANEL)
        self.options.pack(side="right", padx=(8, 0))
        self.info = tk.Label(self.chart_panel, bg=PANEL, fg=MUTED, anchor="w", justify="left",
                             wraplength=740, font=("Segoe UI", 9))
        self.canvas = tk.Canvas(self.chart_panel, bg=PANEL, height=184,
                                highlightthickness=0, width=1)
        self.canvas.pack(fill="x")
        self.canvas.bind("<Configure>", self.schedule_draw)
        self.canvas.bind("<Leave>", self._clear_chart_hover)
        self.canvas.bind("<Motion>", self._trend_pointer)
        self.canvas.bind("<Button-1>", lambda event: self._trend_pointer(event, select=True))
        self.hover = tk.Label(self.chart_panel, bg=INSET, fg=TEXT, anchor="w",
                              padx=10, pady=5, font=("Segoe UI", 9))
        self.details = tk.Frame(self.chart_panel, bg=PANEL)
        self.details.pack(fill="x", pady=(2, 0))
        self.chart_hint = tk.Label(panel_head, text="ⓘ", bg=PANEL, fg=MUTED,
                                   font=("Segoe UI", 11))
        self.chart_hint.tooltip_text = tr("Giờ tập trung và giờ dùng app có thể trùng nhau.")
        self.owner._bind_tooltip(self.chart_hint)
        self.bind("<Destroy>", self._destroy, add="+")
        self._build_options()

    def view_state(self):
        return self.span, self.offset, self.view, self.visible_metrics.copy(), self.daily_selection

    def _destroy(self, event):
        if event.widget is self and self._redraw_after:
            self.after_cancel(self._redraw_after)

    def change_range(self, days):
        self.span, self.offset = days, 0
        self.daily_selection = None
        self.refresh()

    def _range_hover(self, days, entered):
        if days != self.span:
            self.span_buttons[days].config(fg=TEXT if entered else MUTED)

    def shift(self, direction):
        self.offset = max(0, self.offset + direction)
        self.daily_selection = None
        self.refresh()

    def change_view(self, view):
        self.view = view
        self._build_options()
        self.draw()
        # Recompute detail-card geometry before returning to Tk's event loop;
        # otherwise Rhythm's bottom insight cards are briefly clipped by the
        # previous chart view's window height.
        self.update_idletasks()
        if self.owner.current_view == "charts":
            self.owner._fit_window_to_content()

    def _build_options(self):
        for child in self.options.winfo_children():
            child.destroy()
        if self.view != "trend":
            self.chart_hint.pack_forget()
            return
        if not self.chart_hint.winfo_manager():
            self.chart_hint.pack(side="right", padx=(8, 0), before=self.options)
        for key, name in LABELS.items():
            visible = key in self.visible_metrics
            button = self.owner._button(
                self.options, "●  " + tr(name),
                lambda value=key: self.toggle_metric(value), quiet=True)
            button.config(font=("Segoe UI", 8), bg=CARD2 if visible else PANEL,
                          fg=COLORS[key] if visible else MUTED, padx=8, pady=4, radius=8)
            button.pack(side="left", padx=(0, 3))
        marker = tk.Label(self.options, text="●", bg=PANEL, fg=INTERRUPTION,
                          font=("Segoe UI", 8))
        marker.tooltip_text = tr("Gián đoạn")
        marker.pack(side="left", padx=(4, 0))
        self.owner._bind_tooltip(marker)

    def toggle_metric(self, metric):
        if metric in self.visible_metrics:
            if len(self.visible_metrics) == 1:
                return
            self.visible_metrics.remove(metric)
        else:
            self.visible_metrics.add(metric)
        self._build_options()
        self.draw()

    def refresh(self):
        end = date.today() - timedelta(days=self.offset * self.span)
        start = end - timedelta(days=self.span - 1)
        live = self.owner._live_analytics_segment()
        live_interruption = self.owner._live_focus_interruption()
        self.summary = load_summary(self.owner.db, start, end, live, live_interruption)
        self.previous = load_summary(self.owner.db, start - timedelta(days=self.span),
                                     start - timedelta(days=1), live)
        period_text = (f"{start:%d/%m}–{end:%d/%m/%y}" if start.year == end.year
                       else f"{start:%d/%m/%y}–{end:%d/%m/%y}")
        self.period.config(text=period_text)
        self.next.config(state="normal" if self.offset else "disabled")
        if self.offset and not self.today_button.winfo_manager():
            self.today_button.pack(side="right", padx=(0, 7))
        elif not self.offset and self.today_button.winfo_manager():
            self.today_button.pack_forget()
        for days, button in self.span_buttons.items():
            selected = days == self.span
            button.config(fg=FOCUS if selected else MUTED,
                          font=("Segoe UI", 8, "bold" if selected else "normal"))
            self.span_indicators[days].config(bg=FOCUS if selected else BG)
        value, detail = self.cards[0]
        current, previous = self.summary["totals"]["focus"], self.previous["totals"]["focus"]
        value.config(text=self.owner._format_time(current))
        detail.config(text=(tr("{change:+.0f}% so với kỳ trước", change=(current / previous - 1) * 100)
                            if previous else tr("— kỳ trước")),
                      fg=REST if previous and current >= previous else MUTED)
        value, detail = self.cards[1]
        count = self.summary["interruption_count"]
        value.config(text=str(count))
        detail.config(text=(tr("{rate:.1f}/giờ", rate=self.summary["interruptions_per_focus_hour"])
                            if count else tr("Chưa ghi nhận")))
        reasons = self.summary["interruptions_by_reason"]
        detail.tooltip_text = tr("{rate:.1f}/giờ · {app} do app · {manual} thủ công",
                                 rate=self.summary["interruptions_per_focus_hour"],
                                 app=reasons["app_inactive"], manual=reasons["manual"])
        if count:
            detail.tooltip_text += "\n" + tr("Trung bình mỗi lần ngắt") + " · " + self.owner._format_app_clock(
                self.summary["average_interruption"])
            detail.tooltip_text += "\n" + tr("Tổng {time}", time=self.owner._format_app_clock(
                self.summary["interruption_seconds"]))
        self.cards[2][0].config(text=f"{self.summary['active_days']} / {self.span}")
        self.cards[2][1].config(text=(tr("Chuỗi {days} ngày", days=self.summary["longest_streak"])
                                    if self.summary["active_days"] else "—"))
        self.owner.analytics_dirty = False
        self.draw()

    def schedule_draw(self, _event=None):
        if self._redraw_after is None:
            self._redraw_after = self.after_idle(self._scheduled_draw)

    def _scheduled_draw(self):
        self._redraw_after = None
        self._trend_area_photo = None
        self.draw()

    def set_plot_height_limit(self, height):
        """Fit the plot to the visible chart page while retaining its preferred size."""
        self._plot_height_limit = max(120, int(height))
        target = min(self._plot_preferred_height, self._plot_height_limit)
        if int(float(self.canvas.cget("height"))) != target:
            self.canvas.config(height=target)
            self.schedule_draw()

    def _set_plot_height(self, preferred):
        self._plot_preferred_height = int(preferred)
        target = min(self._plot_preferred_height,
                     self._plot_height_limit or self._plot_preferred_height)
        if int(float(self.canvas.cget("height"))) != target:
            self.canvas.config(height=target)
        return target

    def text(self, x, y, value, color=MUTED, anchor="w", size=9):
        return self.canvas.create_text(x, y, text=value, fill=color, anchor=anchor, font=("Segoe UI", size))

    def _set_info(self, value):
        self.info.config(text=value)
        if not self.info.winfo_manager():
            self.info.pack(before=self.canvas, fill="x", pady=(5, 4))

    def _hide_info(self):
        if self.info.winfo_manager():
            self.info.pack_forget()

    def _show_hover(self, value):
        self.hover.config(text=value)
        if not self.hover.winfo_manager():
            self.hover.pack(before=self.details, fill="x", pady=(3, 4))

    def draw(self):
        if self.summary is None or self.canvas.winfo_width() < 20:
            return
        self.canvas.delete("all")
        self.trend_plot = None
        self.hover_day = None
        for child in self.details.winfo_children():
            child.destroy()
        for name, button in self.tabs.items():
            button.config(bg=SELECTED if name == self.view else INSET,
                          fg=TEXT if name == self.view else MUTED)
        if self.view != "trend":
            self.hover.pack_forget()
        if self.view == "trend":
            self._trend()
        elif self.view == "apps":
            self._apps()
        else:
            self._rhythm()
        # Selection details and the app overflow row also change the requested
        # height; fit after all Tk geometry requests from this draw have settled.
        if self.owner.current_view == "charts":
            self.after_idle(self.owner._fit_window_to_content)

    def _trend(self):
        summary = self.summary
        canvas_height = self._set_plot_height(187)
        top, bottom = PLOT_TOP, canvas_height - 37
        self.plot_top, self.plot_bottom = top, bottom
        days = summary["days"]
        data = {key: [summary["daily"][day.isoformat()][key] for day in days]
                for key in LABELS}
        totals = {key: sum(data[key]) for key in LABELS}
        self._hide_info()
        width = self.canvas.winfo_width()
        left, right = 42, width - 14
        visible_values = [value for key in self.visible_metrics for value in data[key]]
        maximum = max(3600, math.ceil(max(visible_values, default=0) / 3600) * 3600)
        ticks = 4 if bottom - top >= 90 else 2
        for index in range(ticks + 1):
            y = bottom - (bottom - top) * index / ticks
            self.canvas.create_line(left, y, right, y, fill=GRID)
            minutes = maximum * index / (60 * ticks)
            label = f"{minutes / 60:g}h" if minutes >= 60 else f"{minutes:g}m" if minutes else "0"
            self.text(left - 8, y, label, anchor="e", size=8)
        step = (right - left) / len(days)
        self.trend_plot = left, right, step
        centers = [left + (index + .5) * step for index in range(len(days))]
        ys = {key: [bottom - value / maximum * (bottom - top) for value in data[key]]
              for key in LABELS}
        focus_points = list(zip(centers, ys["focus"]))
        focus_curve = chart_curve(focus_points, samples=10)
        if "focus" in self.visible_metrics and totals["focus"]:
            area_width = max(1, math.ceil(right - left))
            area = chart_area(
                (area_width, bottom - top + 1),
                [(x - left, y - top) for x, y in focus_curve],
                bottom - top, FOCUS)
            self._trend_area_photo = ImageTk.PhotoImage(area, master=self.canvas)
            self.canvas.create_image(left, top, image=self._trend_area_photo,
                                     anchor="nw", tags="focus-area")
        column_width = max(1, min(21.0, step * .42))
        if "app" in self.visible_metrics:
            for index, value in enumerate(data["app"]):
                if value > 0:
                    x, y = centers[index] - column_width / 2, ys["app"][index]
                    radius = min(column_width * .45, max(2, bottom - y))
                    self.canvas.create_polygon(
                        x, bottom, x, y + radius, x + radius, y, x + column_width - radius, y,
                        x + column_width, y + radius, x + column_width, bottom,
                        fill=shade(APP_SURFACE, APP_USAGE, .62), outline="", smooth=True,
                        splinesteps=8)
        if "rest" in self.visible_metrics and totals["rest"]:
            rest_curve = chart_curve(list(zip(centers, ys["rest"])), samples=10)
            rest_line = [coordinate for point in rest_curve for coordinate in point]
            self.canvas.create_line(*rest_line, fill=REST, width=2, dash=(4, 3), capstyle="round")
        if "focus" in self.visible_metrics and totals["focus"]:
            focus_line = [coordinate for point in focus_curve for coordinate in point]
            self.canvas.create_line(*focus_line, fill=FOCUS, width=2, capstyle="round", joinstyle="round")
            for x, y in focus_points:
                self.canvas.create_oval(x - 2, y - 2, x + 2, y + 2,
                                        fill=FOCUS, outline=PANEL, width=1)
        interruption_max = max(1, max(summary["interruptions_by_day"].values(), default=0))
        for index, day in enumerate(days):
            count = summary["interruptions_by_day"].get(day.isoformat(), 0)
            if count:
                radius = min(step / 3, 1.5 + 2 * count / interruption_max)
                x = centers[index]
                y = bottom + 10
                self.canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                        fill=INTERRUPTION, outline="")
        self.chart_points = []
        for index, day in enumerate(days):
            point_values = {key: ys[key][index] for key in LABELS
                            if key in self.visible_metrics and data[key][index]}
            self.chart_points.append((day, centers[index], point_values))
            if len(days) == 7 or index in {0, len(days) // 4, len(days) // 2, 3 * len(days) // 4, len(days) - 1}:
                self.text(centers[index], canvas_height - 9, f"{day:%d/%m}", anchor="center", size=8)
        if not any(totals.values()) and not summary["interruption_count"]:
            self.text(width / 2, (top + bottom) / 2, tr("Chưa có dữ liệu trong khoảng này"),
                      anchor="center", color=TEXT)
        selected = self.daily_selection
        if selected not in days:
            selected = next((day for day in reversed(days)
                             if any(self.summary["daily"][day.isoformat()][key]
                                    for key in ("app", "focus", "rest"))
                             or self.summary["interruptions_by_day"].get(day.isoformat(), 0)),
                            days[-1])
        self.show_day(selected, clear=False)

    def _trend_pointer(self, event, select=False):
        if self.trend_plot is None:
            return
        left, right, step = self.trend_plot
        if not (left <= event.x < right and self.plot_top <= event.y <= self.canvas.winfo_height()):
            if self.hover_day != self.daily_selection:
                self._clear_chart_hover()
            return
        day = self.summary["days"][min(len(self.chart_points) - 1, int((event.x - left) / step))]
        if select:
            self.show_day(day)
        elif self.hover_day != day:
            self._day_hover(day)

    def _day_hover(self, day):
        self.hover_day = day
        values = self.summary["daily"][day.isoformat()]
        labels = [f"{tr(LABELS[key])} {self.owner._format_time(values[key])}"
                  for key in ("focus", "app", "rest") if key in self.visible_metrics]
        labels.append(f"{tr('Ngắt')} {self.summary['interruptions_by_day'].get(day.isoformat(), 0)}")
        detail = "  ·  ".join(labels)
        self._show_hover(f"{day:%d/%m}   |   {detail}")
        self._draw_chart_highlight(day)

    def _draw_chart_highlight(self, day):
        if self.view != "trend":
            return
        point = next((item for item in self.chart_points if item[0] == day), None)
        self.canvas.delete("hover-indicator")
        if point is None:
            return
        _, x, values = point
        step = self.trend_plot[2]
        marker = self.canvas.create_rectangle(x - step / 2, self.plot_top,
                                              x + step / 2, self.plot_bottom,
                                              fill=CARD2, outline="", tags="hover-indicator")
        self.canvas.tag_lower(marker)
        self.canvas.create_line(x, self.plot_top, x, self.plot_bottom, fill=MUTED, width=1,
                                dash=(2, 2), tags="hover-indicator", state="disabled")
        for key, y in values.items():
            self.canvas.create_oval(x - 4, y - 4, x + 4, y + 4,
                                    fill=COLORS[key], outline=TEXT, width=1,
                                    tags="hover-indicator", state="disabled")

    def _clear_chart_hover(self, _event=None):
        self.canvas.delete("hover-indicator")
        if self.trend_plot is None or self.daily_selection is None:
            self.canvas.delete("plot-tooltip")
        else:
            self._day_hover(self.daily_selection)

    def show_day(self, day, clear=True):
        self.daily_selection = day
        if clear:
            for child in self.details.winfo_children():
                child.destroy()
        self._day_hover(day)
        ranked = sorted(((app, totals.get(day.isoformat(), 0))
                         for app, totals in self.summary["app_days"].items()), key=lambda x: -x[1])
        ranked = [(app, seconds) for app, seconds in ranked if seconds]
        if ranked:
            app, seconds = ranked[0]
            display_app = app if len(app) <= 40 else app[:37] + "…"
            text = f"{display_app} · {self.owner._format_time(seconds)}"
            if len(ranked) > 1:
                text += "  ·  " + tr("+{count} ứng dụng khác", count=len(ranked) - 1)
            label = tk.Label(self.details, text=text, bg=PANEL, fg=MUTED,
                             anchor="w", padx=10, font=("Segoe UI", 9))
            label.pack(fill="x")
            label.tooltip_text = "\n".join(f"{app} · {self.owner._format_time(seconds)}"
                                           for app, seconds in ranked[:8])
            self.owner._bind_tooltip(label)
        else:
            tk.Label(self.details, text=tr("Ngày này chưa có thời gian app được ghi nhận"),
                     bg=PANEL, fg=MUTED, anchor="w", padx=10,
                     font=("Segoe UI", 9)).pack(fill="x")
        if clear:
            self.after_idle(self.owner._fit_window_to_content)

    def _apps(self):
        apps = self.summary["apps"]
        preferred_count = min(5, len(apps))
        canvas_height = self._set_plot_height(max(88, 34 * preferred_count + 8))
        shown_count = min(preferred_count, max(1, int(max(0, canvas_height - 8) / 34)))
        shown = apps[:shown_count]
        row_height = min(34, max(22, (canvas_height - 8) / max(1, len(shown))))
        total = self.summary["totals"]["app"]
        self._set_info(f"{tr('Ứng dụng · {count}', count=len(apps))}  ·  {self.owner._format_time(total)}")
        width = self.canvas.winfo_width()
        for index, (app, seconds) in enumerate(shown):
            y = 4 + index * row_height
            label = app if len(app) < 40 else app[:37] + "…"
            self.text(0, y + row_height * .22, label, color=TEXT, size=9)
            self.text(width - 4, y + row_height * .22,
                      f"{self.owner._format_time(seconds)} · {seconds / max(1, total):.0%}",
                      anchor="e", size=9)
            tag = f"app-{index}"
            line_y = y + row_height * .72
            self.canvas.create_line(4, line_y, width - 4, line_y,
                                    fill=GRID, width=6, capstyle="round", tags=tag)
            self.canvas.create_line(4, line_y, 4 + (width - 8) * seconds / max(1, total), line_y,
                                    fill=COLORS["app"], width=6, capstyle="round", tags=tag)
            hover_text = (f"{app} · {self.owner._format_time(seconds)} · "
                          f"{seconds / max(1, total):.0%}")
            self._bind_plot_tooltip(tag, hover_text)
        if not apps:
            self.text(width / 2, 44, tr("Chưa có dữ liệu app"), anchor="center")
        elif len(apps) > len(shown):
            overflow = tk.Label(self.details, bg=PANEL, fg=MUTED, anchor="w",
                                text=tr("+{count} ứng dụng khác", count=len(apps) - len(shown)),
                                font=("Segoe UI", 9))
            overflow.tooltip_text = "\n".join(
                f"{app} · {self.owner._format_time(seconds)}" for app, seconds in apps[len(shown):len(shown) + 8])
            self.owner._bind_tooltip(overflow)
            overflow.pack(fill="x", pady=2)

    def _rhythm(self):
        summary = self.summary
        canvas_height = self._set_plot_height(195)
        self._hide_info()
        width = self.canvas.winfo_width()
        values = summary["hourly"]
        maximum = max(1, max(values))
        pad, gap = 12, 16
        split = pad + (width - 2 * pad - gap) * .62
        right = width - pad
        plot_left, plot_right = pad, split - 10
        plot_top, plot_bottom = 36, canvas_height - 27
        self.canvas.create_line(split, 18, split, canvas_height - 10, fill=GRID)
        self.text(pad, 15, tr("Theo giờ"), color=TEXT, size=9)
        self.text(split + gap, 15, tr("Theo ngày"), color=TEXT, size=9)
        step = (plot_right - plot_left) / 24
        for fraction in (0.25, 0.5, 0.75, 1):
            y = plot_bottom - (plot_bottom - plot_top) * fraction
            self.canvas.create_line(plot_left, y, plot_right, y, fill=GRID)
        for hour, seconds in enumerate(values):
            x = plot_left + hour * step
            y = plot_bottom - (plot_bottom - plot_top) * seconds / maximum
            tag = f"hour-{hour}"
            if seconds:
                self.canvas.create_rectangle(x + step * .14, y, x + step * .82, plot_bottom,
                                             fill=shade(PANEL, FOCUS, .70), outline="", tags=tag)
                self._bind_plot_tooltip(tag, f"{hour:02}:00 · {self.owner._format_time(seconds)}")
            if hour % 6 == 0:
                self.text(x + step / 2, canvas_height - 12, f"{hour:02}", anchor="center", size=7)
        weekdays = weekday_labels()
        day_left, day_right = split + gap, right
        day_step = (day_right - day_left) / 7
        day_max = max(1, max(summary["weekday"]))
        day_values = summary["weekday"]
        for fraction in (0.25, 0.5, 0.75, 1):
            y = plot_bottom - (plot_bottom - plot_top) * fraction
            self.canvas.create_line(day_left, y, day_right, y, fill=GRID)
        for index, (weekday, seconds) in enumerate(zip(weekdays, day_values)):
            x = day_left + index * day_step
            y = plot_bottom - (plot_bottom - plot_top) * seconds / day_max
            tag = f"weekday-{index}"
            if seconds:
                self.canvas.create_rectangle(x + 4, y, x + day_step - 4, plot_bottom,
                                             fill=shade(PANEL, REST, .70), outline="", tags=tag)
                self._bind_plot_tooltip(tag, f"{weekday} · {self.owner._format_time(seconds)}")
            self.text(x + day_step / 2, canvas_height - 12, weekday, anchor="center", size=7)
        peak_hour = max(range(24), key=values.__getitem__)
        peak_day = max(range(7), key=day_values.__getitem__)
        highlights = tk.Frame(self.details, bg=PANEL)
        highlights.pack(fill="x", pady=(3, 1))
        cards = ((tr("Giờ cao điểm"), f"{peak_hour:02}:00" if values[peak_hour] else "—"),
                 (tr("Ngày cao điểm"), weekdays[peak_day] if day_values[peak_day] else "—"),
                 (tr("Tập trung dài nhất"), self.owner._format_app_clock(summary["longest_focus"])))
        for index, (label, value) in enumerate(cards):
            highlights.columnconfigure(index, weight=1, uniform="rhythm-insight")
            card = tk.Frame(highlights, bg=INSET, padx=10, pady=7)
            card.grid(row=0, column=index, sticky="nsew",
                      padx=(0, 6) if index < 2 else 0)
            tk.Label(card, text=label, bg=INSET, fg=MUTED,
                     font=("Segoe UI", 9)).pack(anchor="w")
            tk.Label(card, text=value, bg=INSET, fg=TEXT,
                     font=("Segoe UI", 12, "bold")).pack(anchor="w", pady=(3, 0))

    def _bind_plot_tooltip(self, tag, text):
        self.canvas.tag_bind(tag, "<Enter>", lambda event: self._plot_tooltip(event, text))
        self.canvas.tag_bind(tag, "<Leave>", lambda _event: self.canvas.delete("plot-tooltip"))

    def _plot_tooltip(self, event, text):
        canvas = self.canvas
        canvas.delete("plot-tooltip")
        width = canvas.winfo_width()
        height = canvas.winfo_height()
        x, y = event.x + 10, event.y - 26
        if y < 4:
            y = event.y + 16
        label = canvas.create_text(x, y, text=text, anchor="w", fill=TEXT,
                                   width=min(300, max(1, width - 20)),
                                   font=("Segoe UI", 9), tags="plot-tooltip", state="disabled")
        left, top, right, bottom = canvas.bbox(label)
        dx = min(0, width - 10 - right)
        dy = max(5 - top, min(0, height - 5 - bottom))
        canvas.move(label, dx, dy)
        backdrop = canvas.create_rectangle(left + dx - 7, top + dy - 4, right + dx + 7, bottom + dy + 4,
                                           fill=INSET, outline=GRID, tags="plot-tooltip", state="disabled")
        canvas.tag_lower(backdrop, label)
