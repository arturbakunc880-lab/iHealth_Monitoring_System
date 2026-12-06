# iHealth — Eye Health Monitoring System (S5)

> A Python + OpenCV + Kivy desktop application that monitors screen-use habits
> through your webcam: face-to-screen distance, blink rate and 20-20-20 break
> reminders.
>
> **iHealth is a wellness tool, not a medical device.** Distances and blink
> rates are webcam-based *estimates*; nothing here diagnoses any condition.

Status: **S5 Phase 2 (core improvements) + UI/UX redesign + care platform +
Phase 3 AI blink detection (MediaPipe).** Phase 3 has been tested
automatically and on real *recorded* face videos — **not yet with a live
webcam on Windows**; see [docs/BLINK_EVALUATION.md](docs/BLINK_EVALUATION.md)
and [PRESENTATION_CHECKLIST.md](PRESENTATION_CHECKLIST.md). Fatigue monitoring
and recommendations (Phase 4), PDF/Excel reports (Phase 6) and sound/voice
alerts (Phase 7) are still to come. The interface already has designed
"arrives in Phase N" states for them; it never shows invented values.

---

## Contents

- [Features](#features)
- [Interface](#interface)
- [Installation (Windows)](#installation-windows)
- [Running the app](#running-the-app)
- [User guide](#user-guide)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [Data & database](#data--database)
- [Configuration](#configuration)
- [Architecture](#architecture)
- [Testing](#testing)
- [Blink detection (Phase 3)](#blink-detection-phase-3)
- [Troubleshooting](#troubleshooting)
- [Changes in S5](#changes-in-s5-phase-2)

---

## Features

| Feature | Description |
|---|---|
| **Distance monitoring** | Detects your face and estimates its distance to the screen. Warns below 40 cm. One-time **calibration** for your face and webcam, and **smoothing** so the value doesn't jump. |
| **AI blink detection** | MediaPipe Face Landmarker (478 landmarks) tracks both eyes independently: Eye Aspect Ratio, openness in % of *your* normal opening, open / partly closed / closed. A blink state machine counts complete blinks, shows partial blinks and long closures separately and rejects noise, head-motion dips and frames of poor quality. Personal 15-second calibration. Falls back to the S4 Haar detector automatically. |
| **Detection quality** | Live 0–100 % quality with plain reasons (too dark, head turned, too far, moving, one eye hidden). Blinks are never counted when quality is insufficient. |
| **Presentation tools** | Built-in *Check setup* (camera, fps, engine, lighting, stability, calibration, 5-blink test, performance, backup), a 30-second clip recorder and a clearly labelled **demo video mode** that never saves data. |
| **Blink rate (BPM)** | Counts full OPEN → CLOSED → OPEN cycles of 70–600 ms. Rolling 60-second rate based only on time you were actually observed. Shows "measuring" for the first 15 s. |
| **Presence detection** | No face for more than 5 s counts as *away*. Away time is not screen time, does not affect the blink rate and pauses the break timer. |
| **20-20-20 breaks** | After 20 minutes of active screen time: a 20-second break with countdown, and monitoring paused. Skip with **S** or the *Skip Break* button. Completed and skipped breaks are both recorded. 5 minutes away restarts the timer. |
| **Statistics** | Day / Week / Month analytics with date navigation: screen time, blink rate, distance and break charts plus the session history (including your imported S4 history). |
| **Eye Health** | Blink frequency, average blink duration and its distribution, complete blinks and long closures — clearly labelled as non-medical estimates. |
| **CSV export** | Sessions, daily summary, every blink, 1-Hz measurements and breaks for a chosen period (Reports screen). |
| **In-app notifications** | Toasts and a notification centre for breaks, sustained too-close posture, camera problems and calibration results — configurable and rate-limited. |
| **Local accounts** | Sign in / create account on this computer (no internet, no server). Passwords are stored only as salted PBKDF2-SHA256 hashes. "Remember me", a one-time recovery code for forgotten passwords, several accounts per PC — each with its own statistics, settings and calibration. |
| **Symptom check-in** | Tick symptoms (eye strain, dry eyes, redness, blurred vision, headache …), choose severity, add notes. iHealth gives self-care tips or suggests seeing an eye-care professional, highlights urgent warning signs, and — after a few check-ins — compares your screen habits on symptom days with other days. Wellness guidance only, not a diagnosis. |
| **Doctors & visits** | Your own list of eye-care contacts (name, specialty, clinic, address, phone, preferred). Book, reschedule, complete or cancel appointments with overlap checks, reminders inside the app and *Add to calendar* (.ics). iHealth does **not** contact clinics — confirm visits with the clinic yourself. |
| **Reliable storage** | SQLite database with transactional saves every 10 s and on exit, automatic recovery from a damaged database file, and a one-time import of S4 `data/stats.json` with a backup. |

Distance and blink monitoring **always run together**. The *Distance* / *Blink*
switch on the Live screen (keys **D**/**B**) only chooses which overlay is drawn
on the video.

---

## Interface

The visual identity is *calm clinical precision*: quiet ink-navy (dark) or warm
paper (light) surfaces, one teal accent, generous spacing, Inter typography and
Lucide line icons. Both themes were designed separately (the light theme is not
an inversion) and switching cross-fades smoothly.

| Screen | What it shows |
|---|---|
| **Overview** | Greeting, hero panel (ring counting down to the next break, status, session / screen / away time, live thumbnail), distance, blink rate, today's screen time and breaks, wellness indicator (Phase 4), recent activity, quick actions |
| **Live Monitoring** | Large mirrored preview with minimal face brackets and eye markers, Distance/Blink overlay switch, face / left eye / right eye status, distance gauge with zones, 2-minute blink-rate sparkline, tracking stability, fps, calibration |
| **Eye Health** | Blink frequency, average blink duration, duration distribution, complete blinks, long closures, blink rate over time, general guidance; fatigue indicator (Phase 4) and partial blinks (Phase 3) |
| **Statistics** | Day/Week/Month with ‹ › navigation, summary cards, 4 charts with hover tooltips, session history table |
| **Reports** | Period picker, summary preview, CSV export (Excel/PDF in Phase 6), recent exports |
| **Profiles** | Name and avatar colour, lifetime statistics (multiple profiles in Phase 5) |
| **Settings** | Theme, reduce motion, camera selection, mirror, thresholds, calibration, notifications, data folder, delete history |

**Responsive:** below 1120 px wide the sidebar collapses to an icon rail; card
grids reflow from 4 → 2 → 1 columns; pages scroll on small windows.

**Break experience:** when a 20-20-20 break starts, a full-window overlay with
an animated countdown ring appears on any screen; *Skip break* (or **S**) ends
it early.  Monitoring is paused during the break.

---

## Installation (Windows)

### 1. Prerequisites

* Windows 10 or 11, 64-bit
* **Python 3.12 (64-bit)** from https://www.python.org/downloads/ — tick
  *"Add python.exe to PATH"* during setup
* A webcam

Check the version in **Command Prompt** (`cmd`):

```bat
py -3.12 --version
```

### 2. Get the project

```bat
git clone https://github.com/ArturBakunc/iHealth_Monitoring_System.git
cd iHealth_Monitoring_System
```

(Or download the ZIP from GitHub, extract it, and `cd` into the extracted folder.)

### 3. Create and activate a virtual environment

```bat
py -3.12 -m venv .venv
.venv\Scripts\activate
```

The prompt now starts with `(.venv)`. In **PowerShell**, use
`.venv\Scripts\Activate.ps1`. If PowerShell blocks the script, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

### 4. Install dependencies

```bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

> **Notes**
> * `requirements.txt` installs **MediaPipe 1.2.3** and **opencv-contrib-python
>   < 5** (OpenCV 5 removed the Haar detector used as fallback). If an older
>   iHealth install left `opencv-python` in your environment, remove it first:
>   `python -m pip uninstall -y opencv-python`, then install the requirements.
> * The AI model `assets\models\face_landmarker.task` (3.6 MB, Google,
>   Apache-2.0) is included, so no internet is needed. If the app says it is
>   missing or damaged: `python tools\download_model.py`.

---

## Running the app

```bat
cd path\to\iHealth_Monitoring_System
.venv\Scripts\activate
python main.py
```

**IDE (PyCharm / IntelliJ / VS Code):** select `.venv\Scripts\python.exe` as the
interpreter and run `main.py` with the project folder as the working directory.

The app opens in a 1280 × 800 window (resizable, minimum 980 × 640).

---

## User guide

### Navigation

Use the sidebar (or **Ctrl+1 … Ctrl+9**). The header shows the page title, the
live status badge (*Monitoring*, *Away*, *Too close*, *On break*,
*No camera*), the notification bell, the theme toggle and your profile.

### First start: your account

The app opens on the sign-in screen. Choose **Create account**, enter a
username and a password (8+ characters, letters and a number). You will be
shown a **recovery code** once — keep it; it is the only way to reset a
forgotten password (*Forgot password?* on the sign-in screen). Tick
*Keep me signed in* to skip the sign-in screen next time. Switch or add
accounts, change your password or delete your account under **Profiles**.

### Symptoms and doctor visits

* **Symptoms** — tick what you feel, choose severity, *Get guidance*. If a visit
  is suggested, *Book a visit* opens the booking form with the reason filled in.
* **Doctors & Visits** — *Add doctor* to build your list, *Book appointment* to
  schedule. Upcoming visits appear on the Overview, and a reminder is shown in
  the app at the time you chose. The calendar button saves an `.ics` file to
  `Documents\iHealth Reports\Calendar` that Outlook/Google Calendar can import.

### Calibrating distance (recommended once)

1. Sit normally, facing the camera.
2. Measure the distance from your eyes to the screen with a ruler or tape measure (for example 50 cm).
3. Click **Calibrate** (Overview quick actions, Live screen or Settings), enter
   the distance and click **Start calibration**.
4. Keep your head still for about 2 seconds while the progress bar on the live
   preview fills. A notification confirms the result.

The calibration is saved and reused on every start. Until you calibrate, the
S4 default constants are used and the distance card says *"uncalibrated"*. If the
face size varies too much during capture (head moving, poor light), the
calibration is rejected and you can try again.

### Exporting data

Reports → choose a period → **Export CSV**. Five CSV files are written to
`Documents\iHealth Reports\iHealth_<period>_<timestamp>\`; a notification
offers to open the folder. Imported S4 sessions are marked
`s4_values_unreliable = yes` (S4 blink figures were computed incorrectly).

---

## Keyboard shortcuts

| Key | Action |
|---|---|
| `D` | Distance overlay on the live preview |
| `B` | Blink overlay on the live preview |
| `S` | Skip the active break |
| `Q` | Quit (saves the session) |
| `Ctrl+1 … Ctrl+9` | Overview, Live, Eye Health, Symptoms, Doctors & Visits, Statistics, Reports, Profiles, Settings (sidebar order) |

Shortcuts are ignored while you are typing in a text field.

---

## Data & database

| What | Where |
|---|---|
| Database | `%APPDATA%\iHealth\ihealth.db` (e.g. `C:\Users\<you>\AppData\Roaming\iHealth\ihealth.db`) |
| S4 history backup | `%APPDATA%\iHealth\backups\stats_s4_backup_<date>.json` |
| Original S4 file | `data\stats.json` in the project. It is read once and **never modified**. |

Set the environment variable `IHEALTH_DATA_DIR` to use a different folder
(portable installs):

```bat
set IHEALTH_DATA_DIR=D:\iHealthData
python main.py
```

**Tables (schema v2):**

| Table | Contents |
|---|---|
| `sessions` | One row per run: start/end, active/away/break seconds, total blinks, averages, breaks completed/skipped, detector |
| `samples` | Distance, BPM and presence, once per second |
| `blinks` | Timestamp and duration of each blink |
| `breaks` | Start, end, duration and outcome (`completed` or `skipped`) |
| `settings` | Distance calibration and your preferences (theme, thresholds, notifications, profile name) |
| `meta` | Schema version, S4 import status |
| `profiles` | Local accounts: username, display name, e-mail, avatar colour, password hash + salt, recovery-code hash |
| `symptom_reports` | Symptom check-ins with severity, notes and the guidance given |
| `doctors` | Your eye-care contacts |
| `appointments` | Booked visits: doctor, time, duration, reason, status, reminder |

Sessions, settings (`user_settings:<id>`) and calibration
(`distance_calibration:<id>`) belong to one profile. When a v1 database is
opened it is upgraded to v2 in one transaction; the **first account you create
adopts all earlier history and settings**, so nothing is lost.

On first start, S4 `data\stats.json` is backed up and imported in a single
transaction. Imported sessions are marked `legacy_unreliable`, because S4
over-estimated BPM and saved a sample count instead of the blink count.

If the database file is damaged, it is renamed to `ihealth.db.corrupt-<date>`
(kept, not deleted) and a new database is created. A message explains this.

---

## Configuration

Most thresholds can be changed in the app under **Settings → Detection & breaks**
(saved per user, applied immediately). The built-in defaults live in
`utils\config.py`:

| Setting | Default | Meaning |
|---|---|---|
| `BlinkConfig.min_close_duration` | 0.07 s | Shorter closures are treated as noise |
| `BlinkConfig.max_close_duration` | 0.60 s | Longer closures are not counted as blinks |
| `BlinkConfig.window_seconds` | 60 s | BPM rolling window |
| `BlinkConfig.min_observation_seconds` | 15 s | Observation time needed before BPM is shown |
| `DistanceConfig.too_close_cm` | 40 cm | Too-close warning threshold (with 3 cm hysteresis) |
| `DistanceConfig.default_reference_*` | 60 cm / 200 px / 640 px | S4 defaults used before calibration |
| `BreakConfig.work_interval_seconds` | 1200 s | Active time before a break |
| `BreakConfig.break_duration_seconds` | 20 s | Break length |
| `BreakConfig.natural_break_reset_seconds` | 300 s | Time away that restarts the work timer |
| `PresenceConfig.away_after_seconds` | 5 s | No face for this long counts as *away* |
| `CameraConfig.camera_index` | 0 | Webcam index — or choose it in Settings → Camera |
| `PersistenceConfig.save_interval_seconds` | 10 s | Auto-save interval |

> **Quick test of the break reminder:** set *Break interval* to 1 min in
> Settings, or use **Take a break** on the Overview screen.

---

## Architecture

```
iHealth_Monitoring_System/
├── main.py                       entry point
├── camera_app.py                 Kivy App: wires storage, monitoring, UI; clocks, notifications, shortcuts
├── core/
│   ├── monitoring_session.py     all monitoring logic (no Kivy, no camera)
│   └── camera_worker.py          background thread: capture → mirror → detect → monitor → overlay
├── detection/                    DetectionResult, MediaPipe Face Landmarker (EAR, quality, zoom),
│                                 eye_metrics (pure geometry), Haar fallback, resilient factory
├── features/                     blink counter, break reminder, distance estimator, presence, stats,
│                                 accounts (local sign-in), symptoms (check-in guidance), care (doctors, appointments, .ics)
├── modes/                        minimal video overlays (distance / blink geometry)
├── database/
│   ├── database_manager.py       SQLite schema and transactional access
│   ├── json_migration.py         one-time S4 stats.json import with backup
│   └── statistics.py             hourly / daily / period / lifetime aggregation queries
├── reports/csv_exporter.py       CSV export (PDF / Excel: Phase 6)
├── ui/
│   ├── theme.py                  design tokens: palettes, type scale, spacing, radii, motion
│   ├── style_helpers.py          colour helpers used by KV rules
│   ├── components.py             buttons, cards, badges, inputs, toggles, rings, gauges, toasts, modals …
│   ├── charts.py                 themed bar / line / sparkline charts with tooltips
│   ├── icons.py                  Lucide glyph map
│   ├── forms.py                  input fields, text areas, check rows, two-column layout
│   ├── shell.py                  sidebar, header, notification centre, page transitions
│   ├── dialogs.py                calibration dialog, break overlay
│   └── screens/                  auth, overview, live, eye_health, symptoms, care, statistics, reports, profiles, settings
├── utils/                        config, paths, camera_manager, user_settings
├── assets/fonts/                 Inter (OFL 1.1) and Lucide icons (ISC) — bundled, works offline
├── data/stats.json               S4 history (import source)
└── tests/                        pytest suite (no webcam needed)
```

**Threads:** the camera worker thread does all OpenCV work and publishes only
the latest frame and snapshot (an immutable packet). On the Kivy main thread a
30 Hz tick uploads the newest frame into one reused texture (only while a
screen with video is visible) and a 4 Hz tick updates the visible screen,
header, sidebar and notifications. CSV export runs on its own thread. Slow
detection therefore cannot freeze the window, and animations never touch the
camera pipeline.

**Design system:** every colour, font size, spacing and radius comes from
`ui/theme.py`; components bind to the live theme so switching theme updates the
whole interface. No screen defines its own styling.

---

## Testing

```bat
.venv\Scripts\activate
python -m pytest
```

Verbose output: `python -m pytest -v`. The tests need no webcam.

Blink detection on a recorded video (your own clip, optional ground truth):

```bat
python tools\evaluate_video.py my_clip.mp4 --truth 1.2 3.4 7.9 --plot ear.png
set IHEALTH_TEST_VIDEO=my_clip.mp4 && python -m pytest -k real_video
``` They drive the
logic with timestamps and test detection results, and they use a temporary data
folder, so your real database is never touched.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| "No camera found at index 0" | Close Teams, Zoom or browser tabs that use the camera. Check Windows *Settings › Privacy & security › Camera* ("Let desktop apps access your camera"). With several cameras, pick another one in iHealth **Settings → Camera**. The app retries every 3 s; *Reconnect camera* retries immediately. |
| Text looks blurry / too small on a high-DPI screen | Kivy follows Windows display scaling. If needed, set `set KIVY_METRICS_DENSITY=1.25` (or 1.5) before `python main.py`. |
| Animations feel slow on an old PC | Settings → Appearance → **Reduce motion**. |
| "Face/eye detection unavailable … OpenCV 5" | `python -m pip install "opencv-python>=4.8,<5"` |
| `ModuleNotFoundError: kivy` / `cv2` | Activate the virtual environment first (`.venv\Scripts\activate`) |
| Window doesn't open / OpenGL error | Update your graphics driver. On remote desktop or VMs, run `set KIVY_GL_BACKEND=angle_sdl2` first. |
| Distance clearly wrong | Use **Calibrate**. Make sure your face is fully visible and evenly lit. |
| No blinks counted / "Unreliable" | Read the reason under the video (too dark, head turned, too far). Light your face from the front, sit 40–80 cm away, face the camera, then *Calibrate* on Live Monitoring. |
| "Basic eye detection in use" | MediaPipe or its model could not start (reason in Settings › About). Run `python -m pip install -r requirements.txt` and `python tools\download_model.py`. |
| Blinks with glasses look wrong | Tilt the screen/lamp so lenses don't reflect into the camera; recalibrate with glasses on. |
| `ImportError: DLL load failed` for mediapipe | Install the *Microsoft Visual C++ Redistributable 2015–2022 (x64)*; iHealth keeps working with Haar meanwhile. |
| "Statistics cannot be saved" | Check that `%APPDATA%\iHealth` is writable, or set `IHEALTH_DATA_DIR`. |

---

## Blink detection (Phase 3)

**How it works.** For each eye the Eye Aspect Ratio (EAR) is computed from six
MediaPipe lid landmarks (three vertical pairs) and converted to *openness*
relative to your own normal open eye (1.0) and closed eye (0.0). A state
machine with hysteresis turns openness into events:

* **complete blink** — closes below 30 % and reopens above 75 %, ≥ 70 ms;
  counted in the blink rate;
* **partial blink** — dips below 60 % but not below 30 %; shown, not counted;
* **long closure** — closed longer than 600 ms; shown separately;
* **rejected** — too short (noise), tracking lost > 150 ms during the event,
  large head motion without full closure, slow lid lowering (looking down).

Frames below the quality threshold (very dark, head turned > 35°, face too
small, fast movement, eyes at the frame edge) are never used for decisions and
are excluded from blink-rate time. Small/far faces are processed as a zoomed
crop. If MediaPipe cannot start or keeps failing, iHealth switches to the Haar
detector and says so.

**Calibration.** Live Monitoring › *Calibrate* (≈ 15 s): look normally for
4 s, then blink fully 3 times. It fails with an explanation when tracking is
unstable, values are implausible or no clear blinks are seen. Saved per
account; *Settings › Reset* returns to automatic learning (2-s learning period).

**On screen.** Per-eye state, openness %, EAR; blink count, rate, last blink
duration, partial/long counts; an 8-second openness graph with thresholds and
event markers; detection quality with reasons; detector, fps and ms/frame.
Unmeasured values show "—" / "Not measured".

**Demo mode.** Settings › *Record 30 s* saves a clip of you to
`Documents\iHealth Demo Videos`. *Play demo video* runs the same detection on
it, labelled **RECORDED DEMO VIDEO · not live**; nothing is saved to your
statistics. Use it only as a backup and tell the audience it is a recording.

Thresholds: `utils/config.py › BlinkConfig`, `detection/eye_metrics.py ›
QualityThresholds`. Results and limitations:
[docs/BLINK_EVALUATION.md](docs/BLINK_EVALUATION.md).

---

## Changes in S5 Phase 2

| Bug | Fix |
|---|---|
| B1 BPM inflated (one blink read as 40 BPM) | BPM = blinks ÷ *observed* seconds in the 60-s window; not shown before 15 s |
| B2 `total_blinks` saved as a sample count (300) | Real blink count saved; each blink also stored with its duration |
| B3 breaks never recorded | Completed and skipped breaks counted and stored |
| B4 dashboard visit reset session and break timer | One session per app run; monitoring continues on the dashboard |
| B5 "session" averages covered ~10 s | Whole-session averages from 1-Hz samples |
| B6 distance and blink were exclusive | One detection pass per frame feeds both |
| B7 averages diluted by no-face zeros | Samples taken only while present; presence tracking added |
| B8 CV on the UI thread; new texture every frame | Background worker thread; reused texture |
| B9 history cards misdrawn | Each card has its own background |
| B10 missing camera or cascade only printed / crashed | On-screen messages, automatic camera retry, DirectShow → MSMF fallback |
| B11 session ended twice on quit | Single cleanup path; idempotent end |
| B12 non-atomic JSON rewrite | SQLite transactions, corruption recovery, S4 import with backup |
| Install | `opencv-python` pinned `<5` (OpenCV 5 removed Haar cascades) |
| Minor | Emoji labels (rendered as boxes) replaced, countdown rounds up, duplicate `main()` removed, `__init__.py` files, `.gitignore`, `__pycache__` untracked |

### UI/UX redesign

* New design system (`ui/theme.py`): separately designed dark and light
  palettes, Inter typography, 4-px spacing grid, radii, shadows, motion with
  a *reduce motion* option; animated theme cross-fade.
* Reusable component library and native, themed charts (no new dependency).
* Seven-section navigation with collapsible sidebar, header with live status,
  notification centre and profile chip; fade-and-slide page transitions.
* All S4/Phase-2 functions preserved: distance and blink monitoring (D/B
  overlay switch), 20-20-20 break with skip (S), calibration, statistics and
  history, quit (Q). The S4 dashboard is now split into Overview (live) and
  Statistics (history); `ui/dashboard.py` was removed.
* New real-data features: statistics by day/week/month, blink-duration
  analysis, CSV export, persisted settings (theme, camera, mirror, thresholds,
  notifications), local profile name/colour, "take a break now", calibration
  reset, delete history.


### Care platform (accounts, symptoms, doctors & visits)

Ideas from the S4 presentation implemented inside the desktop app, offline:

* Sign-in / sign-up screen, local accounts with hashed passwords, recovery
  code, remember-me, multiple accounts with separate data (schema v2 migration).
* Symptom check-in with rule-based, transparent guidance and urgent-sign
  warnings; history and habit patterns from real monitoring data.
* Editable doctor list and local appointment booking: reschedule, complete,
  cancel, in-app reminders, upcoming visit on Overview, `.ics` export.
* No doctors, clinics or reviews are built in — everything shown is what you
  entered. iHealth never books with or contacts a clinic.
