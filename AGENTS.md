# Clocktime AI/developer entry point

Read this file first. Then read `MAINTAINER_NOTES.md`. Do not scan the full
source or generated icon directory unless the requested change needs them.

## Repository map

- `focus-rest-desktop.py`: the complete Tkinter/Windows application.
- `ui_theme.py` and `localization.py`: shared palette and Vietnamese/English copy.
- `MAINTAINER_NOTES.md`: function map, state invariants, validation, and build.
- `README.md`: user-facing behavior and privacy promises.
- `requirements.txt` and `requirements-build.txt`: runtime dependencies and
  pinned release build dependencies.
- `assets/icons/png/`: bundled UI assets; normally do not inspect every file.
- `build-windows.ps1`, `VERSION`, `installer/Clocktime.iss`: Windows release workflow.
- `FocusNghiMat.exe`: older portable build. Local builds and versioned installers
  are kept in `outputs/`.

## Route changes narrowly

- Timer, phase progress, gradient: search for `_toggle_timer`, `_timer_tick`,
  `_current_phase_progress`, `_position_gradient_band`.
- End-time dial: `_load_plan`, `_activate_plan_block`, `_cycle_dial_drag`,
  `_cycle_phase_boundaries`, `_update_cycle_dial`, and `_fit_cycle_target`.
- Presets/custom durations: `_preset_display_text`, `_open_preset_popup`,
  `_apply_preset`, `_open_duration_settings`.
- App tracking and app-focus gate: `_tracker_tick`, `_refresh_dashboard`,
  `_toggle_tracking`, `_app_focus_gate_tick`.
- Activity screen: `_set_view`, `ActivityDashboard._trend`, `_day_hover`, and
  `_draw_heatmap`. Calendar and charts are separate top-level tabs, with the
  calendar first. The preset picker stays on the focus screen.
- Break window and sounds: `_open_break_settings`, `_show_break_overlay`,
  `_play_break_sound`, `_extend_break`.
- Tray/single instance: `_start_tray`, `_hide_to_tray`,
  `acquire_single_instance`, `_poll_instance_event`.

## Non-negotiable behavior

- The large progress bar represents only the active block.
- The circular dial selects the planned end time and preserves the active phase's
  elapsed progress when refitting the remaining plan.
- Custom dropdowns must never call `grab_set`; a hidden popup can lock the UI.
- `Chỉ tính khi dùng app` is disabled unless app tracking is enabled.
- App-focus gating pauses focus only; break and eye-rest phases always run.
- Closing the main window hides to tray; only the tray Exit action fully exits.
- Store only executable names and aggregate seconds. Never collect titles,
  keystrokes, screenshots, or content.
- Keep user data in `%APPDATA%\FocusNghiMat\focus.db`; never commit it.

## Before handoff

Run:

```powershell
python -m py_compile focus-rest-desktop.py activity_dashboard.py activity_analytics.py cycle_planner.py localization.py ui_theme.py
git diff --check
```

Build with the command documented in `MAINTAINER_NOTES.md`. Do not launch the
GUI executable during unattended checks; manual testing belongs to the user.
Do not commit `build/`, `dist/`, `outputs/`, `*.spec`, caches, or local data.

For a Windows release, bump `VERSION`, commit source/docs/assets/dependencies
together, and attach the installer to the release when publishing is requested.
Report the commit hash when updating GitHub.
