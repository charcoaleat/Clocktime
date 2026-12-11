# Clocktime maintainer notes

This file is a short orientation guide for future edits. Read it before opening the full source.

## Project shape

- `focus-rest-desktop.py` is the Tkinter entry point and Windows integration.
- `cycle_planner.py` fits the session plan. `activity_analytics.py` summarizes
  SQLite history, and `activity_dashboard.py` renders the chart view.
- `assets/icons/png/` contains the bundled icon images. The executable expects them under the runtime `icons/` directory.
- `assets/sounds/` contains bundled break WAVs and `SOUND_CREDITS.md`;
  the executable expects them under the runtime `sounds/` directory.
- `%APPDATA%\FocusNghiMat\focus.db` is the user's local SQLite database; do not commit it.
- Build outputs belong in `outputs/` locally and are not source dependencies.

## Where to edit

- Preset constants and icon loading: top of `focus-rest-desktop.py`.
- Language: `localization.py` maps Vietnamese source copy to English. Use
  `tr(message, **values)` for visible strings and keep database keys stable.
  Settings writes `language` as `vi` or `en`. `_change_language` rebuilds the
  main view shell around the existing session and preserves calendar/chart selections.
- Preset presentation: `_preset_display_text` and `_preset_display_labels`. Persisted preset keys remain unchanged for compatibility; UI labels always show focus/short/long values, while a saved custom preset reflects the current three duration settings.
- Plan persistence and block activation: `_load_plan`, `_save_plan`, `_activate_plan_block` (around lines 180–230).
- Main layout: `_build`, with a fixed title bar, compact view switcher, and a
  page that expands with the window. Main views have no vertical scrollbar or
  wheel scrolling; `_fit_window_to_content` grows the window up to the active
  monitor's work area. The focus view is intentionally sparse: the
  clock, one primary action, the end-time dial, and an always-visible app list.
  Its heading is a static label, not a disclosure button. Top navigation has
  separate Tập trung, Hoạt động (calendar), and Biểu đồ views. The preset picker
  is focus-only. The title-bar gear opens General and Breaks on every view. Playback controls belong
  together around Start. App selection sits by its heading, tracking and its
  dependent app-focus mode share a separate group.
- Shared desktop styling: `ui_theme.py`, `SoftButton`,
  `_button`, `_stat_tile`, `_dialog_shell`, and `_open_preset_popup`.
  `SoftButton` uses antialiased Pillow backgrounds and short hover transitions;
  it exposes the small Button API used by state updates, supports keyboard
  invocation, and cleans up animation callbacks and variable traces on destroy.
  Use `_compact_preset_text` on the main view; full labels stay in the dropdown.
  Preset selectors intentionally omit decorative caret/arrow glyphs.
  Break sounds are local bundled WAVs, played asynchronously through
  `winsound.SND_FILENAME`. Keep the visible sound label free of a faux caret;
  the button itself opens the themed popup. Legacy setting names migrate via
  `LEGACY_BREAK_SOUND_NAMES`.
  References for the
  preview are [Untitled UI](https://www.untitledui.com/react/components/buttons)
  for action hierarchy, [Tailwind UI](https://tailwindcss.com/blog/tailwind-ui-now-with-react-and-vue-support)
  public material for dashboard grouping, [ReUI](https://reui.io/components/button-group)
  for compact control groups, and [COSS UI](https://coss.com/ui/docs/components/toggle-group)
  for selection and focus states. These patterns are implemented with Tk widgets.
- Taskbar/tray behavior: `_set_taskbar_style`, `_start_tray`, `_hide_to_tray`, `_show_from_tray`.
  Main window uses an 824 x 550 base size, clamped to the work area.
  Each view grows vertically to fit its content at the current window position.
  Maximize
  button and titlebar double-click maximize have been removed; dragging remains
  available, while minimize and close both hide the window to the notification
  area (system tray). If the tray integration is unavailable, minimize falls
  back to the regular Windows taskbar.
  Multi-monitor placement: `_window_work_area` uses MonitorFromRect/GetMonitorInfoW
  for the reference widget (the main window by default), never the primary-only
  SPI_GETWORKAREA. Resizing/clamping preserves the current monitor; tray restore
  recovers onto the nearest remaining monitor after a display is disconnected.
  Break overlays default to every connected display. The saved
  `break_overlay_screens` setting accepts `all` (default) or `single`;
  single centers on the main window's monitor, even while it is hidden.
  All geometry placement goes through `_place_window` to translate negative
  desktop coordinates into Tk right/bottom-relative offsets. Dropdowns use the
  anchor's monitor work area, including taskbar clearance.
  Tray right-click shows dynamic next-short/long-break estimates, Next phase,
  Start/Pause, Reset current phase, Eye break (20s), Settings, and confirmed
  Exit; no visible Open item. A hidden default item preserves left-click
  restore. Callbacks enqueue actions only; `_poll_tray` rechecks current timer
  state and performs all Tk/SQLite work on the main thread. Exit asks `_confirm`
  before `_close`; Cancel leaves the app/timer intact. Hidden-owner message
  dialogs must not be transient to the withdrawn root and must stay topmost
  so confirmation also appears above the break overlay. Menu state refreshes
  only on running/waiting/phase/started changes, not every timer tick.
- Single-instance startup: `acquire_single_instance` owns a named Windows mutex. A second launch sets the named event, exits immediately, and the primary process receives it through `_poll_instance_event` to restore/raise the existing window.
- Tray remaining-minute badge: `_tray_badge_value`, `_tray_status_title`,
  `_build_tray_badge`, `_update_tray_badge`. Show minutes only while the timer
  runs. Paused, reset, initial, completed, and waiting-for-app states use the
  original logo without numbers. Cache `(minutes_or_None, app_focus_waiting)`
  so pause/resume within the same minute still refreshes the icon and tooltip.
- Windows startup option: `_is_launch_on_startup`, `_write_launch_on_startup`,
  and the toggle in `_open_break_settings`. It is off by default and writes
  only the current user's `Clocktime` value under the Windows Run key.
- Color system, motion and chart rendering: `ui_theme.py` owns the low-glare slate palette,
  lilac focus, mint breaks, blue-gray app activity, amber waiting state, shared
  heatmap levels, and raster helpers. The Focus page and timer bar use wide,
  softly blurred horizontal light ribbons that move slowly only while running;
  pause freezes and dims them. The timer uses a seamless, continuous lilac/mint
  sweep masked by current-phase progress. Settings persist full/subtle/off
  motion modes, which apply to background ribbons, button hover, timer gradient,
  and break overlay. Shortcuts Ctrl+1/2/3 switch tabs; Space toggles the timer
  only outside dialogs, inputs, controls, and the end-time dial. The chart helper
  uses monotone interpolation and a raster fade for the focus area. The break bar
  uses the same texture and rounded-mask helpers. Callbacks stop off-tab and in
  the tray.
  `SoftButton._paint` renders a clipped accent gradient that brightens on hover.
- Custom accent dropdown: `_open_preset_popup` (native `tk.Menu` borders are not themeable on Windows).
  It intentionally does not call `grab_set`: focus controls its lifetime, and its callback runs with `after_idle` only after destruction. A hidden borderless popup must never own input, otherwise it can block the whole app and appear frozen.
- Themed notices and confirmations: `_message_dialog`, `_notify`, `_confirm`; avoid native `tkinter.messagebox`, which breaks the dark theme on Windows.
  Message dialogs use `_dialog_shell(show_header=False)`: one large heading
  and muted body with right-aligned actions (Cancel left of primary). Notices
  have a close icon; confirmations omit it because Cancel already closes safely.
  Escape/window-close also cancel. No question-mark badge or duplicate title strip.
  `_confirm` accepts `action_label` and `destructive`; use task-specific labels
  (Thoát app / Xóa dữ liệu), with muted rose only for destructive actions.
  Focus starts on Cancel for confirmations; preserve `_preferred_focus` during
  modal stacking so Enter/Space use the focused button, not unconditional approval.
  Settings and duration dialogs show one task title in the header and share the
  same SoftButton close control. General and Break settings use the app switches.
- End-time dial: `cycle_planner.fit_remaining`, `_update_cycle_dial`,
  `_cycle_dial_press`, `_cycle_dial_drag`, `_cycle_phase_boundaries`, and
  `_fit_cycle_target`. The circular clock selects a planned end within 12h;
  regular dragging snaps to five minutes, while Shift snaps to the nearest
  planned phase boundary. Its higher-contrast ring previews planned work/rest
  phases. The former lower cycle timeline and its add/remove controls have been
  removed. Refitting preserves elapsed progress and follows the selected rhythm.
  It rebuilds future phases from the rhythm so only the final block may be
  shortened (minimum 1s). Loading a saved plan preserves its total duration and
  rebuilds its phases from the selected rhythm.
- Main phase progress and moving gradient: `_current_phase_progress`, `_current_cycle_progress`, `_update_timer_face`, `_position_gradient_band`, `_draw_timer_bar`. The wave moves across the full track, while elapsed time in the active phase determines the visible mask. Countdown and gradient occupy separate areas. Hover state is held in `timer_bar_hovered`.
- Timer state transitions: `_toggle_timer`, `_timer_tick`, `_complete_phase`, `_reset_timer`.
  `_render_timer` distinguishes Start/Resume (green play), running/Pause (amber
  pause), and waiting-for-app (neutral with amber border). Waiting is not running;
  clicking cancels the automatic wait, as described by its tooltip.
- App tracking/dashboard: `_select_target_app`, `_tracker_tick`, `_refresh_dashboard`.
  The visible tracking action is named `Ghi giờ app` (not `Theo dõi`), since it
  records foreground-app usage, not whether a process is merely running. Keep
  dependency notices and tooltips consistent with this name.
  One-second polling credits time between consecutive matching foreground
  samples with recent input, excluding gaps above two seconds. Confirmed time is
  saved roughly every five seconds or flushed on an app/day change, disable,
  removal, or exit. SQLite totals feed the calendar, charts, and today's app rows
  through `load_app_activity`. Removing an app keeps its recorded history.
- App-focus gate: `_tracked_app_is_active`, `_pause_for_app_focus`, `_app_focus_gate_tick`, `_toggle_app_focus_mode`.
  `_tracking_switch_image` caches on/off/disabled images shared with Settings.
  `Theo app` shows a switch and is disabled
  while tracking is off. Do not turn this into a second independent tracker.
- Rest notification: `_open_break_settings`, `_apply_break_overlay_geometry`, `_show_break_overlay`, `_update_break_overlay`, `_extend_break`, `_dismiss_break_overlay`, `_skip_break_from_overlay`. It is a non-modal `Toplevel`; never add `grab_set`, because the main timer must keep ticking. Start/end sounds have separate enabled/name settings and preview through `_play_break_sound`. `_extend_break` changes only the active `phase_seconds`; it does not rewrite `plan_blocks`.
  Break display has Gọn/Vừa/Lớn sizes (600 x 480, 740 x 520, 900 x 620),
  expanded for requested content/DPI and clamped inside work-area margins.
  Content stays centered at all sizes. Persist `break_overlay_size` with
  compact/medium/large keys; default medium. Legacy fullscreen/invalid values
  migrate to medium. Fullscreen is not offered. Opacity remains configurable
  (80% by default), independent of size.
  `_break_work_areas` enumerates display work areas once per break with
  EnumDisplayMonitors. Each window in `break_overlay_windows` owns its clock,
  progress canvas and raster cache; one update loop drives all windows from the
  same timer. Hide/skip/extend actions affect the whole break, not one display.
  Start sound plays only once. Saving display settings during a visible break
  recreates its windows without replaying sound or resetting the countdown.
  Start audio is requested before window creation; `_reveal_break_overlay` reveals
  the withdrawn window after 650 ms, then fades to the configured opacity over
  800 ms with smoothstep easing. Never use blocking sleeps or force keyboard focus.
  `_draw_break_progress` composites a single raster per frame, with cached
  per-pixel periodic textures, bilinear subpixel sampling, and an antialiased
  capsule mask. Do not restore the old 40-segment canvas shimmer (visible steps).
  The motion accumulator uses monotonic frame deltas independently of phase
  progress: one-second timer corrections and Extend must not move the highlight
  backwards. It freezes while paused. The overlay targets 60 fps with render-time
  compensation, slows to 10 fps when paused, reuses one PhotoImage via paste,
  and stops setting window alpha once the fade completes. Progress still reflects
  the active break only, including extensions.
  `_dismiss_break_overlay` must cancel both delayed reveal and animation callbacks
  and clear canvas references; hiding the window must not stop the break timer.
- Per-app rows: `AppUsageRow` draws the name, daily counter, remove control, and
  compact rounded dark background, muted static usage fill, and remove control
  on a canvas; `app_usage_rows` owns references.
  The remove control is two thin canvas lines directly on the row (no boxed
  button), with a subtle hover emphasis and a right-side 42px hit area. Keep it inside
  the right-side padding so it does not overlap the counter.
  `_update_app_clocks` updates seconds, not animation frames. Database totals
  are refreshed by `_refresh_dashboard`, with confirmed unsaved seconds added
  from `tracking_seconds`. The fill follows `seconds / (seconds + 3600)`:
  1h = half width, 3h = 75%, no daily target or four-hour cap. No shimmer,
  easing, wave, or repeating animation; inactive apps retain their recorded fill.
  Text stays above the fill and long names ellipsize before the counter.
- Activity analytics: `activity_analytics.load_summary` reads foreground-app
  aggregates and timer segments into daily/app/hour/weekday summaries.
  `ActivityDashboard` is a separate top-level view from the activity calendar.
  Trend combines a purple focus area and line, blue app columns, a dashed
  mint break line, and rose interruption dots. The time series can be toggled
  individually. Hover highlights a day and clicking selects its app breakdown.
  App and focus totals intentionally remain separate because they can overlap.
  The dashboard retains app and rhythm detail views and 7/30/90-day
  navigation. Chart panels use compact fixed heights and short detail lists to
  fit the window without page scrolling. The chart page groups range controls,
  period navigation, KPI cards, and a single bordered panel for view tabs,
  series controls, chart, hover, and selected-day details. `_fit_window_to_content`
  expands this page to fit and returns to base size outside charts.
  Initial activity and chart ranges are both seven days. Rhythm charts place
  hour and weekday distributions side by side and use three compact insight
  cards. Window resizing preserves its current position, clamping only at the
  work-area edges.
  Chart sizing runs after each completed draw, not just on tab entry: day/app
  details can add height after the canvas is mapped. `_fit_window_to_content`
  measures shell chrome and uses `ActivityDashboard.set_plot_height_limit` to
  fit preferred plot sizes into the monitor work area. Trend hover/axes and
  Rhythm plots use the fitted height; Apps limits visible rows and retains
  overflow totals in a tooltip. No main page view enables vertical scrolling;
  the window expands to the monitor work-area limit instead.
  Trend selection defaults to the latest day with activity; the detail strip
  shows its app/focus/rest/interruptions and leading apps.
  `focus_interruptions` records start,
  end, reason (`manual` or `app_inactive`), and elapsed seconds. App inactivity
  includes either a different foreground app or prolonged user idle, as detected
  by the existing focus gate. A crash closes stale open interruptions at zero
  duration so app downtime is not counted. History starts with this version and
  exports to CSV; older pause causes cannot be inferred. `timer_segments` starts at the first run after this feature is
  installed; legacy `focus_sessions` are shown only as older focus rows. Break
  durations and continuous-run statistics are not backfilled or guessed. The
  focus-hours tile uses this same daily summary and live segment, so new timer
  sessions appear there without waiting for a legacy focus-session row.
- Heatmap/export: `_draw_heatmap`, `_export_csv`; CSV now also includes saved
  `timer_segments`.
  Heat levels are fixed at 0, 1–29, 30–119, 120–239, and 240+ minutes; the build-time legend widgets expose the same thresholds through themed tooltips.

## Important invariants

1. The large timer bar is progress for the current block only. Use `_current_phase_progress()`.
2. The end-time dial adjusts the remaining plan; do not reintroduce the lower
   cycle timeline or add/remove controls without a new request.
3. `plan_blocks` is the source of truth for block durations. `phase_seconds` mirrors the active block; update both when selecting a block.
4. Do not put unsupported options such as `highlightthickness` on `tk.Menu` (Tk raises at startup). Those options are valid for many widgets, but not menus.
5. Keep countdown text above progress/gradient canvas items with `canvas.tag_raise(timer_items["clock"])`.
6. Tracking records only foreground executable names and aggregate seconds after recent input; it does not collect window titles, keystrokes, screenshots, or content.
   The selected app list, `tracking_enabled`, and `app_focus_mode` intentionally persist across restarts.
7. Closing the window withdraws it to the tray; only `_close()` exits and closes SQLite. Keep timer/tracker callbacks alive while hidden.
8. App-focus gating applies only to `focus`. Never pause `short`, `long`, or `eye` phases when a selected app is inactive. Automatic app pauses must preserve the current focus segment rather than saving/resetting it.
   `app_focus_mode` is a child of `tracking`: its UI is disabled while tracking is off, and initialization must not restore it unless `tracking_enabled` is also true.
9. The rest overlay must be dismissed on phase change, reset, skip, and app exit. Hiding the overlay does not pause or reset the underlying break.
10. Keep the single-instance mutex handle alive until `_close()`. Do not replace the named event with a blocking wait on Tk's UI thread.

## Fast validation

```powershell
python -m py_compile focus-rest-desktop.py activity_dashboard.py activity_analytics.py cycle_planner.py localization.py ui_theme.py
git diff --check
```

Do not launch the executable as part of an unattended build check. The app is a Windows GUI and is intended for manual testing.

## Build

Follow the Windows build commands in [`README.md`](README.md). `VERSION` supplies
the installer filename, installed app version, and Windows executable metadata.
`build-windows.ps1` checks Python syntax, bundles the app and assets with
PyInstaller under a version-specific `build/release-<version>` directory, and
compiles `installer/Clocktime.iss` with Inno Setup. Version-specific staging
keeps a prior executable open for manual review without blocking a new build.
The folder layout lets the installed app start directly from disk without
unpacking itself at each launch.

Keep `AppId`, the install path, the app's single-instance mutex and the Windows
AppUserModelID stable across releases. The installer asks users to exit a running
copy before replacing files. It preserves an enabled Windows startup setting and
targets the installed executable. Uninstall clears that entry if it still points
to the installed copy. The database under `%APPDATA%\FocusNghiMat\` stays outside
the installer and uninstaller.

## Change handoff format

### Local build 1.5.5

- Removed the main page's vertical scrollbar and wheel scrolling; focus,
  activity and charts fit the window and the window grows to the monitor's work
  area. Chart range selection is now a flat text control with a single active
  underline, not pills inside a backing panel.
- Syntax validation and package build passed. GUI appearance remains for
  manual review.

### Local build 1.5.4

- Removed the square backing panel behind the chart range choices; inactive
  ranges now sit directly on the page. Preset rows use a softer, near-flat
  radius with more inset and vertical breathing room, without a nested frame.
- Syntax validation and package build passed. UI appearance remains for manual
  review.

### Local build 1.5.3

- Preset dropdown now has a one-pixel theme border, more horizontal room,
  tighter spacing and a soft selected state with a muted violet label. Width is
  based on the longest localized preset and capped to the anchor monitor.
- Syntax validation and package build passed. GUI remains for user review.

### Local build 1.5.2

- Switching analytics sub-tabs now flushes Tk geometry and immediately refits
  the Charts window; prevents the Rhythm insight row from being clipped during
  the prior tab's shorter window size.
- Syntax validation and package build passed. GUI remains for user review; do
  not launch it as part of unattended checks.

### Local build 1.5.1

- Fits Charts after drawing and adapts the plot height instead of requiring
  page scrolling; window expansion preserves position within its monitor.
- The end-time dial uses dedicated saturated violet/mint colors, thicker
  break arcs and fine phase dividers. Main timer/theme colors are unchanged.
- Installer: `outputs/release/Clocktime-Setup-1.5.1-x64.exe`. Unpacked executable:
  `build/release-1.5.1/dist/Clocktime/Clocktime.exe`.
- Validation: Python syntax, `git diff --check`, and installer build passed.
  Headless geometry checks passed 48 combinations of work areas, fixed content
  and preferred plot heights, including a negative-coordinate monitor. These
  checks do not open Tk windows or the activity database.
- GUI review remains manual. No app/installer is launched by validation;
  this build has not been committed or published.

### Local build 1.5.0

- Added persistent Full/Subtle/Off motion settings, guarded page/playback
  shortcuts, and a live phase/countdown indicator outside the Focus tab.
- Smoothed the focus trend using monotone interpolation that preserves daily
  values. Shared palette and raster helpers remain in `ui_theme.py`; visible
  copy remains in `localization.py`.
- Installer: `outputs/release/Clocktime-Setup-1.5.0-x64.exe`. Unpacked executable:
  `build/release-1.5.0/dist/Clocktime/Clocktime.exe`.
- Syntax and installer build passed. GUI behavior and visuals still require
  the user's manual review; do not imply those were tested. This local build
  has not been committed or published to GitHub.

When handing this repo to another agent/developer, report only:

- requested behavior and the relevant function(s),
- files changed and why,
- validation commands/results,
- executable output path (if built),
- anything not manually tested.
