# Focus & Nghỉ mắt (Clocktime)

A small Windows desktop app for focus/rest cycles, eye-break reminders, and a daily activity heatmap.

## Download

Download the latest Windows build from [GitHub Releases](https://github.com/charcoaleat/Clocktime/releases/latest). For the installed version, run `Clocktime-Setup-<version>-x64.exe` and open **Clocktime** from the Windows Start menu. The installer is per user and includes Python and the app's dependencies. If a portable or installed copy is running, choose **Thoát Clocktime** from its tray menu and confirm before installing.

To try it without installing, download and extract `Clocktime-<version>-portable-x64.zip`, then run `Clocktime/Clocktime.exe` from the extracted folder. Keep the whole folder together. The installer and portable build share the same local history and settings.

To update, run the newer installer over the existing installation. The activity history and settings stay in `%APPDATA%\FocusNghiMat\focus.db`, including when uninstalling. If Clocktime was already set to start with Windows, setup points that setting at the installed copy.

The older `FocusNghiMat.exe` in the repository is a portable build. It shares the same data and single-instance behavior as the installed app.

## Features

- Switch between Tiếng Việt and English under **Settings → General → Language**. Click Save to apply it in the current session. Clocktime remembers the language when reopened.
- A focused timer dashboard with configurable work/rest durations and a circular end-time dial. Drag the triangular end marker to choose when the plan should finish; hold Shift while dragging to snap to a phase boundary.
- The dial distinguishes work with violet arcs and breaks with thicker mint arcs, separated by dark hairlines so short breaks remain visible. Hover for the color key.
- A low-overhead remaining-time bar whose continuously travelling gradient is masked by current progress. Hovering the large bar shows completion percentage; moving away restores the countdown.
- A low-glare slate palette with lilac focus states, soft mint break states, and restrained blue-gray app activity. The Focus background uses slow, blurred horizontal ribbons while the timer is running; they settle and dim when it is paused.
- Set motion to Full, Subtle, or Off in Settings. Keyboard shortcuts switch between the three tabs with Ctrl+1/2/3 and start or pause the timer with Space. The live phase and countdown stay visible at the top while viewing activity or charts.
- Focus timer, four ready-made work/rest rhythms, custom durations, and a 20-second eye-rest option.
- Optional tracking for multiple chosen Windows apps. Time counts only while a selected app is foreground and there has been keyboard/mouse activity in the previous 75 seconds. Other apps do not count.
- Optional app-focus mode: work phases pause in a **Chờ app** state whenever none of the selected apps is being actively used, then resume automatically. Rest and eye-break phases always keep running.
- Tracking controls share one compact row: **Ghi giờ app** enables usage logging and unlocks **Theo app** for the focus timer.
- Stretchly-style break screen: entering a rest phase plays a selected sound before a centered countdown card fades in. Start and end sounds are independently configurable, with preview. Choose Gọn / Vừa / Lớn size (Vừa by default); all stay windowed, never fullscreen. Opacity remains configurable (80% by default). An animated progress bar shows the current break. It can be hidden, skipped, or extended by 30 seconds, 1 minute, or 3 minutes without changing later breaks.
- Single-instance behavior: opening the executable again brings the existing Clocktime window forward instead of starting another copy.
- Closing the window keeps Clocktime running in the Windows notification area; double-click its tray icon to restore it, or choose **Thoát** to exit fully.
- The calendar and charts have separate tabs and default to a week. The trend chart shows focus as a smooth, data-faithful curve with an area fill, app time as columns, breaks as a dashed line, and interruptions as dots. Hover for daily values or app breakdowns. The interruption summary distinguishes manual pauses from app inactivity and shows average pause length. The Apps and Rhythm views show app usage shares, peak focus hours and weekdays, and the longest recorded focus stretch. Main views expand to the current monitor's usable height rather than showing a vertical scrollbar.
- Charts resize the window in place after their details are drawn and fit the plot height to the current monitor's work area, without a page scrollbar. Smaller chart layouts retain axis labels and move additional app rows into an overflow summary with a tooltip.
- Hovering each heatmap legend color explains its exact activity-time threshold.
- Local-only storage in `%APPDATA%\FocusNghiMat\focus.db`.

Ready-made rhythms are starting points rather than a single optimum: Pomodoro 25/5/20, balanced 50/10/30, deep focus 75/15/30, and short sprint 12/3/15. Research supports short breaks for vigor and fatigue reduction, while overall performance effects vary; the app keeps custom timing available.
Custom work/rest durations are opened from the **Tùy chỉnh** item at the bottom of the rhythm dropdown; there is no duplicate settings button beside it.
Rhythms are displayed as **focus / short break / long break**, for example `50 / 10 / 30`. The end-time dial can refit the remaining plan while preserving progress in the current phase.

Break windows appear on all connected displays by default. In Settings, choose
**Tất cả màn hình** or **Một màn hình**; the latter uses the display containing
Clocktime. All break windows share one countdown, and hiding, skipping or
extending a break updates them together.

## Icon credits

Icons are bundled from the original SVGs in Lucide and Tabler Icons, then included as PNG assets for the Windows UI. The app displays those assets directly without redrawing icon paths. Matching license files ship with the source and in the executable bundle.

- Lucide: https://lucide.dev/icons/ (ISC license)
- Tabler Icons: https://tabler.io/icons (MIT license)

License copies and original SVG files are in `assets/icons/`.

## Choosing the app to track

1. Use the app you want to count for a few seconds.
2. Return to Clocktime and click **+** beside the tracking section.
3. Confirm the displayed executable name; repeat to add more apps.
4. Enable **Ghi giờ app** to log time spent actively using selected apps.
5. Optionally enable **Theo app** to pause work phases automatically when you switch away or become idle. Break countdowns keep running.

Selected apps, tracking on/off state, and app-focus mode persist across restarts. The tracker stores selected executable names and aggregate seconds only. It does not capture window titles, keystrokes, content, screenshots, or click details.

## Run from source

Requires Windows and Python 3.10 or later with Tk support:

```powershell
python -m pip install -r requirements.txt
python focus-rest-desktop.py
```

## Build the Windows installer

Use Windows, Python 3.11 x64, and [Inno Setup 6.7.4](https://github.com/jrsoftware/issrc/releases/tag/is-6_7_4). From the repository root:

```powershell
py -3.11 -m venv .venv-release
.\.venv-release\Scripts\python.exe -m pip install -r requirements-build.txt
.\build-windows.ps1 -Python .\.venv-release\Scripts\python.exe
```

Pass `-InnoCompiler 'C:\path\to\ISCC.exe'` if Inno Setup is installed in a custom location. The installer is written to `outputs/release/` with its version in the filename. The unpacked app lives in `build/release-<version>/dist/Clocktime/`. Build and install the newer package after changing the source and bumping [`VERSION`](VERSION).

## Maintainer quick reference

AI agents and developers should start with [`AGENTS.md`](AGENTS.md), then read [`MAINTAINER_NOTES.md`](MAINTAINER_NOTES.md). Together they provide a compact task map, state invariants, exact functions, build commands, and validation checks without requiring a full-source read first.
