# Focus & Nghỉ mắt (Clocktime)

A small Windows desktop app for focus/rest cycles, eye-break reminders, and a daily activity heatmap.

## Download

Get `FocusNghiMat.exe` from the repository's latest release (or from the repository files if no release is published yet). The app is a standalone Windows executable; Python is not required.

## Features

- A focused timer dashboard with configurable work/rest durations and an editable timeline of work/rest blocks.
- A low-overhead remaining-time bar with a single moving gradient highlight and the active phase countdown inside its cycle segment.
- Focus timer, four ready-made work/rest rhythms, custom durations, and a 20-second eye-rest option.
- Optional tracking for multiple chosen Windows apps. Time counts only while a selected app is foreground and there has been keyboard/mouse activity in the previous 75 seconds. Other apps do not count.
- An activity calendar with 1-week, 1-month, and 3-month views, plus CSV export.
- Local-only storage in `%APPDATA%\FocusNghiMat\focus.db`.

Ready-made rhythms are starting points rather than a single optimum: Pomodoro 25/5, balanced 50/10, deep focus 75/15, and short sprint 12/3. Research supports short breaks for vigor and fatigue reduction, while overall performance effects vary; the app keeps custom timing available.

## Icon credits

Icons are bundled from the original SVGs in Lucide and Tabler Icons, then included as PNG assets for the Windows UI. The app displays those assets directly without redrawing icon paths. Matching license files ship with the source and in the executable bundle.

- Lucide: https://lucide.dev/icons/ (ISC license)
- Tabler Icons: https://tabler.io/icons (MIT license)

License copies and original SVG files are in `assets/icons/`.

## Choosing the app to track

1. Open the app you want to count and leave it in the foreground for at least five seconds.
2. Return to Clocktime and click **+** beside the tracking section.
3. Confirm the displayed executable name; repeat to add more apps.
4. Set **Theo dõi: Bật**. Switch away when you are not working in a selected app; time in other apps will not be counted.

Tracking starts off each time the timer app is opened. The tracker stores selected executable names and aggregate seconds only. It does not capture window titles, keystrokes, content, screenshots, or click details.

## Run from source

Requires Windows and Python 3.10 or later with Tk support:

```powershell
python focus-rest-desktop.py
```

To rebuild the standalone executable:

```powershell
python -m pip install pyinstaller
python -m PyInstaller --onefile --noconsole --name FocusNghiMat --add-data "assets/icons/png;icons" focus-rest-desktop.py
```

The executable is created in `dist/`.

## Maintainer quick reference

See [`MAINTAINER_NOTES.md`](MAINTAINER_NOTES.md) before making changes. It documents the state model, the exact functions for the timeline/gradient/tracker, build commands, validation checks, and the invariants that prevent regressions.
