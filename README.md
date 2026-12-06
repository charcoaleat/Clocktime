# Focus & Nghỉ mắt (Clocktime)

A small Windows desktop app for focus/rest cycles, eye-break reminders, and a daily activity heatmap.

## Download

Get `FocusNghiMat.exe` from the repository's latest release (or from the repository files if no release is published yet). The app is a standalone Windows executable; Python is not required.

## Features

- A moving horizontal timeline for four 50-minute focus blocks, three 10-minute breaks, and a 30-minute long break.
- A live “next milestone” countdown, such as time remaining until the next eye break.
- Focus timer, short/long rest presets, and a 20-second eye-rest option.
- Optional tracking for one chosen Windows app. Only counts time while that app is foreground and there has been keyboard/mouse activity in the previous 75 seconds. Other apps do not count.
- A six-month GitHub-style activity calendar, weekly/monthly totals, and CSV export.
- Local-only storage in `%APPDATA%\FocusNghiMat\focus.db`.

## Choosing the app to track

1. Open the app you want to count and leave it in the foreground for at least five seconds.
2. Return to Focus & Nghỉ mắt and click **Chọn app vừa dùng**.
3. Confirm the displayed executable name.
4. Click **Bật theo dõi app**. Switch away when you are not working in that app; time in other apps will not be counted.

Tracking starts off each time the timer app is opened. The tracker stores the target app's executable name and aggregate seconds only. It does not capture window titles, keystrokes, content, screenshots, or click details.

## Run from source

Requires Windows and Python 3.10 or later with Tk support:

```powershell
python focus-rest-desktop.py
```

To rebuild the standalone executable:

```powershell
python -m pip install pyinstaller
python -m PyInstaller --onefile --noconsole --name FocusNghiMat focus-rest-desktop.py
```

The executable is created in `dist/`.
