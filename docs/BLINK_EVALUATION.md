# Blink detection — evaluation (Phase 3)

**Status: tested automatically and on real *recorded* face videos. NOT yet
tested with a live webcam on Windows.** Do not call the feature
presentation-ready until the real-world checklist in
`PRESENTATION_CHECKLIST.md` has been completed on the presentation laptop.

## 1. What was tested

| Level | What | Result |
|---|---|---|
| Unit tests | Blink state machine and calibration with synthetic EAR sequences: complete, partial, long closure, 1-frame glitch, consecutive blinks, flutter, landmark loss (short / long / while open), one eye missing / unreliable, no face, noisy EAR (5 seeds), 3 different eye baselines, gaze-down drift, head-motion dips, wink, refractory | **all pass** (`tests/test_blink_detector.py`) |
| Integration tests | Session with landmark detections, low-quality frames never counted, BPM excludes unreliable time, calibration saved per profile, demo session never saved, Haar fallback path, detector fallback (missing / damaged model, runtime errors), video source / recorder, presentation check | **all pass** (`tests/test_phase3_integration.py`) |
| Real recorded videos | Full pipeline (MediaPipe Tasks API + state machine) on 4 public face videos of 4 different people, frame-by-frame | see §2 |
| App, end to end | Real app on Linux/Xvfb with a recorded video standing in for the webcam: sign-in → live tracking → calibration → presentation check → demo mode → back to live | works; no errors |
| **Live webcam, Windows** | — | **not done (no camera in the build environment)** |

## 2. Real-video results

Ground truth was made by looking at every frame (eye crops) of the four
videos, independently of the EAR signal: 56 blinks, including one 0.65 s slow
closure. Videos: close-up (25 fps), webcam-style backlit clip (30 fps),
half-body indoor (25 fps), person often looking down and turning the head
±30° (25 fps). Nobody wears glasses.

| Condition | Recall | Precision |
|---|---|---|
| **With personal calibration** (all 56 blinks) | **56/56 = 100 %** | **56/56 = 100 %** |
| No calibration, all blinks (2 s learning period) | 51/56 = 91 % (all 5 misses inside the first 2.3 s) | 51/51 = 100 % |
| No calibration, after learning period | 49/49 = 100 % | 49/49 = 100 % |
| Darker image (35 %) | 48/49 | 48/48 |
| Very dark (18 %, face brightness ~25/255) | 46/49 | 46/46 |
| Very dark + sensor noise | 37/49 = 76 % | 37/38 = 97 % |
| Overexposed | 48/49 | 48/48 |
| Noise / blur / heavy JPEG | 49/49 | 49/49 |
| Face 3× smaller (sitting ~3× farther) | 48/49 | 48/48 |
| Low resolution (320 px wide) | 49/49 | 49/49 |
| Head roll 15° | 48/49 | 48/48 |
| Strong side light | 48/49 | 48/48 |
| Side light + dark | 44/49 = 90 % | 44/44 |
| Half frame rate (12–15 fps) | 48/49 | 48/48 |

(The "after learning period" rows count blinks after 2.5 s. One scoring-script
artefact — a correctly detected blink at 2.34 s counted as false positive by
the time filter — was removed from the earlier runs.)

**Behaviour under bad conditions:** recall drops, precision stays high — the
detector stops counting (and says why) instead of inventing blinks.

Detection speed: 18–28 ms per frame on the build machine (CPU only), 24–27 fps
end to end in the app.

## 3. Problems found and fixed during evaluation

1. Head-pose limits were too strict (person looking down at 26–35° pitch lost
   blinks) → limits widened; real blinks barely move the pose estimate (≤ 4°).
2. Blinks during head turns were rejected → motion rule now only rejects
   events that never fully close (motion can fake a shallow dip, not a closure).
3. Person with variable eye opening: two blinks merged → reopen threshold
   0.80 → 0.75, baseline percentile 80 → 75.
4. Gaze-down deadlock (baseline never adapted after looking down for long) →
   baseline re-anchors after a "gaze change".
5. Far faces: MediaPipe found the face in only 12 % of frames → automatic
   zoom on the face region (Haar-guided when lost) → 99.6 %.
6. Very dark images were blocked entirely → two levels: < 20 blocked,
   20–45 warning.
7. A blink judged "partial" in my first annotation (6.33 s) turned out, after
   zooming in, to be a complete blink blurred by motion — the detector was right.

## 4. Not tested — must be checked on the real setup

* Live webcam on the presentation laptop (Windows 10/11, its camera driver,
  auto-exposure, real frame rate).
* **Glasses** (reflections can hide the eye) — no glasses in the test videos.
* The room's real lighting, the presenter's real distance.
* Long sessions (> 10 minutes) of live use.

## 5. How to reproduce / test your own recordings

```
.venv\Scripts\python tools\evaluate_video.py my_clip.mp4 --truth 1.2 3.4 7.9 --plot ear.png
.venv\Scripts\python tools\evaluate_video.py my_clip.mp4 --perturb dark,noise
```
