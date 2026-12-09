# Clocktime maintainer notes

This file is a short orientation guide for future edits. Read it before opening the full source.

## Project shape

- `focus-rest-desktop.py` is the complete Windows/Tkinter application. It is intentionally a single file so the standalone build stays simple.
- `assets/icons/png/` contains the bundled icon images. The executable expects them under the runtime `icons/` directory.
- `assets/sounds/` contains bundled break WAVs and `SOUND_CREDITS.md`;
  the executable expects them under the runtime `sounds/` directory.
- `%APPDATA%\FocusNghiMat\focus.db` is the user's local SQLite database; do not commit it.
- Build outputs belong in `outputs/` locally and are not source dependencies.

## Where to edit

- Constants, colors, presets, and icon loading: top of `focus-rest-desktop.py`.
- Preset presentation: `_preset_display_text` and `_preset_display_labels`. Persisted preset keys remain unchanged for compatibility; UI labels always show focus/short/long values, while a saved custom preset reflects the current three duration settings.
- Plan persistence and block activation: `_load_plan`, `_save_plan`, `_activate_plan_block` (around lines 180–230).
- Main layout: `_build`, with a fixed title bar, compact view switcher, and a
  vertically scrollable page. The focus view is intentionally sparse: the
  clock, one primary action, timeline, and an always-visible app list.
  Its heading is a static label, not a disclosure button. The
  activity view owns stats and the heatmap. The timeline consumes its wheel
  events before the page scroll handler runs.
  The compact toolbar combines navigation/preset/settings. Playback controls
  belong together around Start; only add/remove pair actions belong to the
  timeline. App selection sits by its heading, tracking and its dependent
  app-focus mode share a separate group. Short plans fill the timeline width;
  long plans preserve readable block widths and scroll horizontally.
- Shared desktop styling: palette constants at the top, `SoftButton`,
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
- Single-instance startup: `acquire_single_instance` owns a named Windows mutex. A second launch sets the named event, exits immediately, and the primary process receives it through `_poll_instance_event` to restore/raise the existing window.
- Tray remaining-minute badge: `_build_tray_badge`, `_update_tray_badge`; updates only when the displayed minute changes.
- Custom accent dropdown: `_open_preset_popup` (native `tk.Menu` borders are not themeable on Windows).
  It intentionally does not call `grab_set`: focus controls its lifetime, and its callback runs with `after_idle` only after destruction. A hidden borderless popup must never own input, otherwise it can block the whole app and appear frozen.
- Themed notices and confirmations: `_message_dialog`, `_notify`, `_confirm`; avoid native `tkinter.messagebox`, which breaks the dark theme on Windows.
- Timeline scrolling/drawing: `_draw_timeline`, `_draw_timeline_scrollbar`, `_timeline_mousewheel`.
- Main phase progress and moving gradient: `_current_phase_progress`, `_current_cycle_progress`, `_update_timer_face`, `_position_gradient_band`, `_draw_timer_bar`. The wave moves across the full track, while elapsed time in the active phase determines the visible mask. Countdown and gradient occupy separate areas. Hover state is held in `timer_bar_hovered`.
- Timer state transitions: `_toggle_timer`, `_timer_tick`, `_complete_phase`, `_reset_timer`.
- App tracking/dashboard: `_select_target_app`, `_tracker_tick`, `_refresh_dashboard`.
- App-focus gate: `_tracked_app_is_active`, `_pause_for_app_focus`, `_app_focus_gate_tick`, `_toggle_app_focus_mode`. The poll is intentionally faster than the five-second activity logger so focus resumes promptly.
- Rest notification: `_open_break_settings`, `_apply_break_overlay_geometry`, `_show_break_overlay`, `_update_break_overlay`, `_extend_break`, `_dismiss_break_overlay`, `_skip_break_from_overlay`. It is a non-modal `Toplevel`; never add `grab_set`, because the main timer must keep ticking. Start/end sounds have separate enabled/name settings and preview through `_play_break_sound`. The persisted display defaults are 80% opacity and `large` centered size. `_extend_break` changes only the active `phase_seconds`; it does not rewrite `plan_blocks`.
- Per-app live counters: `_update_app_clocks`; database totals are refreshed by `_refresh_dashboard`, with the sub-five-second active interval added from `last_sample` for a smooth count-up display.
- Heatmap/export: `_draw_heatmap`, `_export_csv`.
  Heat levels are fixed at 0, 1–29, 30–119, 120–239, and 240+ minutes; the build-time legend widgets expose the same thresholds through themed tooltips.

## Important invariants

1. The large timer bar is progress for the current block only. Use `_current_cycle_progress()`; do not divide by the sum of all plan blocks.
2. The lower timeline is the only horizontally scrollable area. Keep the `CHU KỲ` label outside `timeline_canvas` so it does not move with the blocks.
   Phase selection intentionally uses `<Double-Button-1>`; do not change it back to a single-click binding.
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
python -m py_compile focus-rest-desktop.py
git diff --check
```

Do not launch the executable as part of an unattended build check. The app is a Windows GUI and is intended for manual testing.

## Build

```powershell
pyinstaller --clean --noconfirm --onefile --noconsole `
  --name FocusNghiMat `
  --distpath outputs `
  --icon "assets/icons/png/clocktime-app.png" `
  --add-data "assets/icons/png;icons" `
  --add-data "assets/sounds;sounds" focus-rest-desktop.py
```

Use a descriptive output name for iteration (for example `FocusNghiMat-CurrentCycle.exe`). Do not commit `build/`, `dist/`, `*.spec`, `__pycache__/`, or local databases.

## Change handoff format

When handing this repo to another agent/developer, report only:

- requested behavior and the relevant function(s),
- files changed and why,
- validation commands/results,
- executable output path (if built),
- anything not manually tested.
