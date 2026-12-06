# iHealth — Eye Health Monitoring System

> A Python desktop application that watches your screen habits through an
> ordinary webcam: how often you blink, how close you sit, and whether you take
> breaks. Everything runs offline and stays on your computer.
>
> **iHealth is a wellness tool, not a medical device.** Distances and blink
> rates are webcam-based *estimates*; nothing here diagnoses any condition.

Project S5 — Faculty of Computer Science and Applied Mathematics,
French University in Armenia (UFAR), 2026–2027.

---

## Contents

- [Features](#features)
- [Screens](#screens)
- [Installation (Windows)](#installation-windows)
- [Running the app](#running-the-app)
- [User guide](#user-guide)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [How blink detection works](#how-blink-detection-works)
- [Evaluation](#evaluation)
- [Data & database](#data--database)
- [Configuration](#configuration)
- [Architecture](#architecture)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [Team](#team)

---

## Features

| Feature | Description |
|---|---|
| **AI blink detection** | MediaPipe Face Landmarker (478 points) tracks both eyes. The Eye Aspect Ratio (EAR) is converted to *openness* relative to your own eyes; a state machine counts complete blinks and reports partial blinks and long closures separately, rejecting noise, head motion and poor frames. Very fast blinks are counted one by one. Falls back to a Haar Cascade detector automatically. |
| **Personal blink calibration** | 15 seconds: look normally for 4 s, then blink fully 3 times. |
| **Blink rate** | Blinks in the last 60 s divided by the time your eyes were actually observed; shown after 15 s of observation. |
| **Distance monitoring** | Estimates your face-to-screen distance with personal calibration and smoothing; warns below 40 cm. |
| **Detection quality** | Live 0–100 % score with plain reasons (too dark, head turned, too far, moving). Blinks are never counted from unreliable frames. |
| **Presence detection** | No face for 5 s counts as *away*: screen time and the break timer stop. |
| **20-20-20 breaks** | After 20 minutes of active screen time, a full-window 20-second break with a countdown. Skip with **S**. Completed and skipped breaks are both recorded. 5 minutes away restarts the timer. |
| **Statistics** | Day / week / month views with charts and the session history. |
| **Eye Health** | Blink frequency, average blink duration and its distribution, complete blinks and long closures. |
| **CSV export** | Sessions, daily summary, every blink, 1-Hz measurements and breaks for a chosen period. |
| **Notifications** | In-app toasts and a notification centre for breaks, sitting too close and camera problems. |
| **Safe storage** | Local SQLite database, saved every 10 s and on exit in one transaction, with automatic recovery from a damaged file. |
| **Desktop shortcut** | Start the app with one double-click, without a terminal window. |

Distance and blink monitoring always run together. The *Distance* / *Blink*
switch on the Live screen (keys **D**/**B**) only chooses which overlay is drawn.

---

## Screens

| Screen | What it shows |
|---|---|
| **Overview** | Ring counting down to the next break, status, session / screen / away time, distance, blink rate, today's totals, recent activity, quick actions |
| **Live Monitoring** | Mirrored camera preview with face and eye markers, distance gauge, per-eye state and openness, 8-second openness graph, blink-rate sparkline, detection quality, calibration |
| **Eye Health** | Blink frequency, average duration, duration distribution, complete blinks, long closures, blink rate over time, guidance |
| **Statistics** | Day / Week / Month with date navigation, summary cards, four charts with hover tooltips, session history |
| **Reports** | Period picker, summary preview, CSV export, recent exports |
| **Settings** | Theme, reduce motion, camera, mirror, thresholds, calibration, notifications, data folder, delete history |

Light and dark themes; below 1120 px the sidebar collapses to an icon rail.

---

## Installation (Windows)

**Prerequisites:** Windows 10/11 (64-bit), **Python 3.12 (64-bit)** with
"Add python.exe to PATH" ticked, Git and a webcam.

```bat
git clone https://github.com/arturbakunc880-lab/iHealth_Monitoring_System.git
cd iHealth_Monitoring_System
py -3.12 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

In PowerShell, activate with `.venv\Scripts\Activate.ps1` (if blocked, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once).

> `requirements.txt` installs MediaPipe 1.2.3 and `opencv-contrib-python<5`.
> If an older `opencv-python` is installed, remove it first:
> `python -m pip uninstall -y opencv-python`.
> The AI model `assets\models\face_landmarker.task` is included; if it is
> missing or damaged, run `python tools\download_model.py`.

---

## Running the app

```bat
.venv\Scripts\activate
python main.py
```

**Without a terminal:** create a desktop shortcut whose target is
`<project>\.venv\Scripts\pythonw.exe "<project>\main.py"`, with the project
folder as *Start in* and `assets\icon\ihealth.ico` as its icon. When started
this way, the app writes its log to `%APPDATA%\iHealth\ihealth.log`.

---

## User guide

**Navigation.** Use the sidebar or **Ctrl+1 … Ctrl+6**. The header shows the
status (*Monitoring*, *Away*, *Too close*, *On break*, *No camera*), the
notification bell and the theme toggle.

**Calibrating distance (recommended once).** Sit normally, measure the distance
from your eyes to the screen (for example 50 cm), click **Calibrate**, enter
the distance and keep your head still for about 2 seconds. The calibration is
saved; until then default values are used.

**Calibrating blinks (recommended once).** Live Monitoring → **Calibrate**: look
normally for 4 s, then blink fully 3 times.

**Breaks.** When the break starts, look about 6 m (20 ft) away until the
countdown ends. Press **S** or *Skip break* to end it early, or use
*Take a break* on the Overview to start one now.

**Exporting data.** Reports → choose a period → **Export CSV**. Five CSV files
are written to `Documents\iHealth Reports\`.

---

## Keyboard shortcuts

| Key | Action |
|---|---|
| `D` | Distance overlay on the live preview |
| `B` | Blink overlay on the live preview |
| `S` | Skip the active break |
| `Q` | Quit (saves the session) |
| `Ctrl+1 … Ctrl+6` | Overview, Live, Eye Health, Statistics, Reports, Settings |

---

## How blink detection works

For each eye the **Eye Aspect Ratio** is computed from six eyelid landmarks
(`detection/eye_metrics.py`) and converted to *openness*: 1.0 = your normal
open eye, 0.0 = closed. A state machine with hysteresis
(`features/blink_detector.py`) turns openness into events:

* **complete blink** — closes below 30 % and reopens above 75 %, at least 70 ms;
  counted in the blink rate;
* **fast blinking** — after a full closure, reopening above 60 % and closing
  again starts a new blink, so rapid blinks are counted one by one;
* **partial blink** — dips below 60 % but not below 30 %; shown, not counted;
* **long closure** — closed longer than 600 ms; shown separately;
* **rejected** — too short, tracking lost > 150 ms, large head motion without a
  full closure, or slow lid lowering (looking down).

Frames below the quality threshold (very dark, head turned > 35°, face too
small, fast movement, eyes at the frame edge) are never used and are excluded
from blink-rate time. Faces far from the camera are processed as a zoomed crop.

---

## Evaluation

The detector was checked frame by frame on four recorded face videos of four
people (2,217 frames, 56 blinks marked by hand):

| Condition | Blinks found | False detections |
|---|---|---|
| With personal calibration | 56 / 56 | 0 |
| Without calibration, after the 2 s learning period | 49 / 49 | 0 |
| Dark image (18 % brightness) | 46 / 49 | 0 |
| Face three times smaller | 48 / 49 | 0 |
| Half frame rate (12–15 fps) | 48 / 49 | 0 |
| Very dark with sensor noise | 37 / 49 | 1 |

Processing time is 18–28 ms per frame on a CPU (24–27 fps end to end). Under
bad conditions recall drops but precision stays high: the detector stops
counting and explains why. Details: [docs/BLINK_EVALUATION.md](docs/BLINK_EVALUATION.md).
To test your own recording: `python tools\evaluate_video.py my_clip.mp4 --truth 1.2 3.4`.

---

## Data & database

| What | Where |
|---|---|
| Database | `%APPDATA%\iHealth\ihealth.db` |
| Log (when started without a terminal) | `%APPDATA%\iHealth\ihealth.log` |
| CSV exports | `Documents\iHealth Reports\` |

Set the environment variable `IHEALTH_DATA_DIR` to use a different folder.

| Table | Contents |
|---|---|
| `sessions` | One row per run: start/end, active/away/break seconds, total blinks, averages, breaks completed/skipped, detector |
| `samples` | Distance, blink rate and presence, once per second |
| `blinks` | Timestamp and duration of each blink |
| `breaks` | Start, end, duration and outcome (`completed` or `skipped`) |
| `settings` | Calibration and your preferences |

If the database file is damaged, it is renamed to `ihealth.db.corrupt-<date>`
(kept, not deleted) and a new one is created.

---

## Configuration

Most thresholds can be changed in **Settings** (saved and applied immediately).
Defaults live in `utils\config.py`:

| Setting | Default | Meaning |
|---|---|---|
| `BlinkConfig.min_close_duration` | 0.07 s | Shorter closures are noise |
| `BlinkConfig.max_close_duration` | 0.60 s | Longer closures are not blinks |
| `BlinkConfig.window_seconds` | 60 s | Blink-rate window |
| `BlinkConfig.min_observation_seconds` | 15 s | Observation needed before the rate is shown |
| `DistanceConfig.too_close_cm` | 40 cm | Too-close warning (3 cm hysteresis) |
| `BreakConfig.work_interval_seconds` | 1200 s | Active time before a break |
| `BreakConfig.break_duration_seconds` | 20 s | Break length |
| `BreakConfig.natural_break_reset_seconds` | 300 s | Time away that restarts the timer |
| `PresenceConfig.away_after_seconds` | 5 s | No face for this long counts as away |
| `PersistenceConfig.save_interval_seconds` | 10 s | Auto-save interval |

---

## Architecture

```
iHealth_Monitoring_System/
├── main.py                 entry point (log file when started without a console)
├── camera_app.py           Kivy app: wires storage, monitoring and the UI
├── core/
│   ├── monitoring_session.py   all monitoring logic (no Kivy, no camera)
│   └── camera_worker.py        background thread: capture → detect → monitor → overlay
├── detection/              MediaPipe Face Landmarker, EAR and quality (eye_metrics),
│                           Haar fallback, resilient detector factory
├── features/               blink detector and calibration, blink counter, distance
│                           estimator, break reminder, presence tracker, statistics
├── modes/                  video overlays (distance / blink)
├── database/               SQLite schema and access, statistics queries
├── reports/                CSV export
├── ui/                     theme, components, charts, shell, dialogs, screens/
├── utils/                  config, paths, camera manager, user settings
├── assets/                 fonts, icons, AI model, app icon
├── tools/                  model download, video evaluation
└── tests/                  pytest suite (no webcam needed)
```

All OpenCV and MediaPipe work runs on the camera worker thread; the interface
only reads the newest immutable frame packet (video at 30 Hz, screen updates at
4 Hz), so slow detection never freezes the window.

---

## Testing

```bat
.venv\Scripts\activate
python -m pytest
```

146 tests cover detection, blinks, calibration, distance, presence, breaks, the
database, statistics and export. They need no webcam and use a temporary data
folder, so your real database is never touched.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| "No camera found" | Close other apps using the camera (Teams, Zoom, browser). Check *Windows Settings › Privacy & security › Camera*. Choose another camera in **Settings → Camera**. |
| No blinks counted / "Unreliable" | Read the reason under the video. Light your face from the front, sit 40–80 cm away, face the camera, then **Calibrate**. |
| Distance clearly wrong | Use **Calibrate** with your face fully visible and evenly lit. |
| "Basic eye detection in use" | MediaPipe or its model could not start. Run `python -m pip install -r requirements.txt` and `python tools\download_model.py`. |
| Blinks with glasses look wrong | Avoid reflections on the lenses; recalibrate with glasses on. |
| `ModuleNotFoundError: kivy` / `cv2` | Activate the virtual environment first. |
| Window doesn't open / OpenGL error | Update the graphics driver; on remote desktop run `set KIVY_GL_BACKEND=angle_sdl2` first. |
| Shortcut does nothing | Check `%APPDATA%\iHealth\ihealth.log`. |
| "Statistics cannot be saved" | Make sure `%APPDATA%\iHealth` is writable, or set `IHEALTH_DATA_DIR`. |

---

## Team

| Member | Role |
|---|---|
| Artur Bakunts | Testing and features — 20-20-20 break reminder, presence detection, desktop shortcut, automated tests |
| Tigran Gabrielyan | Backend, detection engine — MediaPipe, Eye Aspect Ratio, blink detection, calibration, distance, camera thread |
| Grigor Avagyan | Backend, data and services — SQLite database, statistics, CSV export, notifications, settings |
| Hayk Harutyunyan | Research lead — eye-strain literature, blink datasets, thresholds, evaluation |
| Gor Ghazaryan | UI/UX and frontend — detection quality check, themes, charts, screens |

Mentor: Kristina Sargsyan.
