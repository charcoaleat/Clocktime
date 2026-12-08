# Clocktime AI/developer entry point

Read this file first. Then read `MAINTAINER_NOTES.md`. Do not scan the full
source or generated icon directory unless the requested change needs them.

## Repository map

- `focus-rest-desktop.py`: the complete Tkinter/Windows application.
- `MAINTAINER_NOTES.md`: function map, state invariants, validation, and build.
- `README.md`: user-facing behavior and privacy promises.
- `requirements.txt`: runtime/build dependencies.
- `assets/icons/png/`: bundled UI assets; normally do not inspect every file.
- `FocusNghiMat.exe`: current packaged Windows release copied from a successful
  PyInstaller build. Local iteration builds live outside the repository.

## Route changes narrowly

- Timer, phase progress, gradient: search for `_toggle_timer`, `_timer_tick`,
  `_current_phase_progress`, `_position_gradient_band`.
- Editable timeline: `_load_plan`, `_activate_plan_block`, `_draw_timeline`.
- Presets/custom durations: `_preset_display_text`, `_open_preset_popup`,
  `_apply_preset`, `_open_duration_settings`.
- App tracking and app-focus gate: `_tracker_tick`, `_refresh_dashboard`,
  `_toggle_tracking`, `_app_focus_gate_tick`.
- Break window and sounds: `_open_break_settings`, `_show_break_overlay`,
  `_play_break_sound`, `_extend_break`.
- Tray/single instance: `_start_tray`, `_hide_to_tray`,
  `acquire_single_instance`, `_poll_instance_event`.

## Non-negotiable behavior

- The large progress bar represents only the active block.
- Timeline blocks switch on double-click, not single-click.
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
python -m py_compile focus-rest-desktop.py
git diff --check
```

Build with the command documented in `MAINTAINER_NOTES.md`. Do not launch the
GUI executable during unattended checks; manual testing belongs to the user.
Do not commit `build/`, `dist/`, `outputs/`, `*.spec`, caches, or local data.

When updating GitHub, copy the final successful build to `FocusNghiMat.exe`,
commit source/docs/assets/dependencies together, and report the commit hash.
