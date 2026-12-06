# iHealth — presentation checklist (blink detection)

Blink detection is **presentation-ready only when every line in part B has
been ticked on the presentation laptop, in the presentation room.**
Automated tests and recorded-video tests (docs/BLINK_EVALUATION.md) are not
enough on their own.

## A. The day before

- [ ] Install / update: `python -m pip install -r requirements.txt`, then
      `python -m pytest -q` → all tests pass.
- [ ] Settings › About shows **Detector: mediapipe** (not haar).
- [ ] Windows Settings › Privacy › Camera: desktop apps allowed.
- [ ] Close Teams / Zoom / browser tabs that use the camera.
- [ ] Laptop on the charger, power mode "Best performance".
- [ ] Record **2 backup clips** (Settings › Record 30 s): one normal, one with
      slow, clear blinks. Check that they play in demo mode.

## B. Real-world testing — fill in honestly

For each row: blink exactly 10 times, slowly and naturally, and write down
what iHealth counted (blink counter on Live Monitoring).

| # | Condition | Blinks made | Counted | Partial shown | OK? |
|---|---|---|---|---|---|
| 1 | Normal room light, 50–60 cm, facing screen | 10 | | | |
| 2 | Dimmer light (one lamp off) | 10 | | | |
| 3 | Window / bright light behind you | 10 | | | |
| 4 | Distance 80–100 cm (standing presenter) | 10 | | | |
| 5 | Head slightly turned (~20°) | 10 | | | |
| 6 | Looking down at notes, then back | 10 | | | |
| 7 | **With glasses** (if you or a volunteer wear them) | 10 | | | |
| 8 | Another person (different eye shape), after their calibration | 10 | | | |
| 9 | 20 s with eyes open, no blinks → counter must not change | 0 | | | |
| 10 | 10 half-blinks (lids only halfway) → should appear as *partial*, not counted | 0 | | | |
| 11 | Close eyes 2 s → *long closure*, not a blink | 0 | | | |
| 12 | Cover the camera 5 s → "No face", nothing counted, recovers afterwards | 0 | | | |

Pass rule: rows 1–6 within ±1 blink, rows 9–12 exactly as described.
If a row fails: improve light/position, recalibrate, repeat.

## C. In the room, 15 minutes before

- [ ] **Camera** — Live Monitoring shows your face, badge "Live".
- [ ] **Lighting** — light in front of you, no bright window behind; Detection
      quality ≥ 75 %, no warning under the video.
- [ ] **Calibration** — Live › *Calibrate* → "Calibration complete".
- [ ] **Stability** — sit where you will present; "Face found in 100 % of
      recent frames".
- [ ] **Blink counting** — Live › *Check setup* → all green, blink test
      "counted 5 of 5". Report saved in Documents\iHealth Reports\Presentation checks.
- [ ] **Performance** — ≥ 15 fps, ≤ 40 ms/frame (shown under the openness graph).
- [ ] Backup clip present (Settings › Blink detection & presentation).

## D. During the presentation

* Explain the screen: per-eye state, openness %, EAR, the openness graph with
  the closed-threshold line, quality meter.
* Good demo moves: normal blinks (counter +1), a half blink (orange
  "partial", not counted), eyes closed 2 s ("long closure"), turning away
  (status "Unreliable"/"No face", nothing counted).
* **If the camera or light fails:** Live › *Check setup* › *Play demo video*
  (or Settings › Demo mode). The app shows **"RECORDED DEMO VIDEO · not live"**
  on the video and "Demo video" in the header — say so to the audience.
  Never present the recording as live detection. *Back to live camera*
  returns to the webcam.

Remember: iHealth is a wellness tool, not a medical device.
