# Focus & Nghỉ mắt (Clocktime)

A small Windows desktop app for focus/rest cycles, eye-break reminders, and a daily activity heatmap.

## Download

Get `FocusNghiMat.exe` from the repository's latest release (or from the repository files if no release is published yet). The app is a standalone Windows executable; Python is not required.

## Features

- A focused timer dashboard with configurable work/rest durations and an editable timeline of work/rest blocks.
- Timeline blocks require a double-click to switch phase, preventing accidental jumps while scrolling or inspecting the plan.
- A low-overhead remaining-time bar whose continuously travelling gradient is masked by current progress. Hovering the large bar shows completion percentage; moving away restores the countdown.
- Focus timer, four ready-made work/rest rhythms, custom durations, and a 20-second eye-rest option.
- Optional tracking for multiple chosen Windows apps. Time counts only while a selected app is foreground and there has been keyboard/mouse activity in the previous 75 seconds. Other apps do not count.
- Optional app-focus mode: work phases pause in a **Chờ app** state whenever none of the selected apps is being actively used, then resume automatically. Rest and eye-break phases always keep running.
- Tracking controls share one compact row: **Theo dõi app** is the parent control, while **Chỉ tính khi dùng app** is available only when tracking is enabled.
- Stretchly-style break screen: entering a rest phase opens a themed countdown window. Start and end sounds are independently enabled and selected from five choices, each with preview. Opacity and size are configurable; the default is a large centered window at 80% opacity rather than full screen. It can be hidden, skipped, or extended by 30 seconds, 1 minute, or 3 minutes without changing later breaks.
- Single-instance behavior: opening the executable again brings the existing Clocktime window forward instead of starting another copy.
- Closing the window keeps Clocktime running in the Windows notification area; double-click its tray icon to restore it, or choose **Thoát** to exit fully.
- An activity calendar with 1-week, 1-month, and 3-month views, plus CSV export.
- Hovering each heatmap legend color explains its exact activity-time threshold.
- Local-only storage in `%APPDATA%\FocusNghiMat\focus.db`.

Ready-made rhythms are starting points rather than a single optimum: Pomodoro 25/5/20, balanced 50/10/30, deep focus 75/15/30, and short sprint 12/3/15. Research supports short breaks for vigor and fatigue reduction, while overall performance effects vary; the app keeps custom timing available.
Custom work/rest durations are opened from the **Tùy chỉnh** item at the bottom of the rhythm dropdown; there is no duplicate settings button beside it.
Rhythms are displayed as **focus / short break / long break**, for example `50 / 10 / 30`. A saved custom rhythm shows its actual three values in the main control.

## Icon credits

Icons are bundled from the original SVGs in Lucide and Tabler Icons, then included as PNG assets for the Windows UI. The app displays those assets directly without redrawing icon paths. Matching license files ship with the source and in the executable bundle.

- Lucide: https://lucide.dev/icons/ (ISC license)
- Tabler Icons: https://tabler.io/icons (MIT license)

License copies and original SVG files are in `assets/icons/`.

## Choosing the app to track

1. Open the app you want to count and leave it in the foreground for at least five seconds.
2. Return to Clocktime and click **+** beside the tracking section.
3. Confirm the displayed executable name; repeat to add more apps.
4. Enable **Theo dõi app**. Switch away when you are not working in a selected app; time in other apps will not be counted.
5. Optionally enable **Chỉ tính khi dùng app**. While it is active, work-phase countdowns run only when a selected app is in active use; break countdowns are never gated. This child control is unavailable while app tracking is off.

Selected apps, tracking on/off state, and app-focus mode persist across restarts. The tracker stores selected executable names and aggregate seconds only. It does not capture window titles, keystrokes, content, screenshots, or click details.

## Run from source

Requires Windows and Python 3.10 or later with Tk support:

```powershell
python focus-rest-desktop.py
```

To rebuild the standalone executable:

```powershell
python -m pip install pyinstaller pillow pystray
python -m PyInstaller --onefile --noconsole --name FocusNghiMat --icon "assets/icons/png/clocktime-app.png" --add-data "assets/icons/png;icons" focus-rest-desktop.py
```

The executable is created in `dist/`.

## Maintainer quick reference

AI agents and developers should start with [`AGENTS.md`](AGENTS.md), then read [`MAINTAINER_NOTES.md`](MAINTAINER_NOTES.md). Together they provide a compact task map, state invariants, exact functions, build commands, and validation checks without requiring a full-source read first.
