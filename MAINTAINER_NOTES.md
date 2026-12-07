# Clocktime maintainer notes

This file is a short orientation guide for future edits. Read it before opening the full source.

## Project shape

- `focus-rest-desktop.py` is the complete Windows/Tkinter application. It is intentionally a single file so the standalone build stays simple.
- `assets/icons/png/` contains the bundled icon images. The executable expects them under the runtime `icons/` directory.
- `%APPDATA%\FocusNghiMat\focus.db` is the user's local SQLite database; do not commit it.
- Build outputs belong in `outputs/` locally and are not source dependencies.

## Where to edit

- Constants, colors, presets, and icon loading: top of `focus-rest-desktop.py`.
- Plan persistence and block activation: `_load_plan`, `_save_plan`, `_activate_plan_block` (around lines 180–230).
- Main layout: `_build` (around line 500).
- Timeline scrolling/drawing: `_draw_timeline`, `_draw_timeline_scrollbar`, `_timeline_mousewheel`.
- Main phase progress and moving gradient: `_current_phase_progress`, `_current_cycle_progress`, `_position_gradient_band`, `_draw_timer_bar`.
- Timer state transitions: `_toggle_timer`, `_timer_tick`, `_complete_phase`, `_reset_timer`.
- App tracking/dashboard: `_select_target_app`, `_tracker_tick`, `_refresh_dashboard`.
- Heatmap/export: `_draw_heatmap`, `_export_csv`.

## Important invariants

1. The large timer bar is progress for the current block only. Use `_current_cycle_progress()`; do not divide by the sum of all plan blocks.
2. The lower timeline is the only horizontally scrollable area. Keep the `CHU KỲ` label outside `timeline_canvas` so it does not move with the blocks.
3. `plan_blocks` is the source of truth for block durations. `phase_seconds` mirrors the active block; update both when selecting a block.
4. Do not put unsupported options such as `highlightthickness` on `tk.Menu` (Tk raises at startup). Those options are valid for many widgets, but not menus.
5. Keep countdown text above progress/gradient canvas items with `canvas.tag_raise(timer_items["clock"])`.
6. Tracking records only foreground executable names and aggregate seconds after recent input; it does not collect window titles, keystrokes, screenshots, or content.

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
  --add-data "assets/icons/png;icons" focus-rest-desktop.py
```

Use a descriptive output name for iteration (for example `FocusNghiMat-CurrentCycle.exe`). Do not commit `build/`, `dist/`, `*.spec`, `__pycache__/`, or local databases.

## Change handoff format

When handing this repo to another agent/developer, report only:

- requested behavior and the relevant function(s),
- files changed and why,
- validation commands/results,
- executable output path (if built),
- anything not manually tested.
