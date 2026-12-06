"""
tools/evaluate_video.py
───────────────────────
Run iHealth's blink detection (MediaPipe + BlinkDetector) on a recorded video
and print every detected event.  Optionally compare with a hand-made
ground-truth list of blink times and report precision / recall.

Usage (Windows):
    .venv\\Scripts\\python tools\\evaluate_video.py my_recording.mp4
    .venv\\Scripts\\python tools\\evaluate_video.py my_recording.mp4 --truth 1.2 3.4 7.9
    .venv\\Scripts\\python tools\\evaluate_video.py my_recording.mp4 --plot ear.png

Ground truth: the times (seconds) at which you saw a *complete* blink.  The
easiest way to make it is to count blinks out loud while recording, or to step
through the video in a player.

The video is processed frame by frame using its own timestamps, so results do
not depend on the speed of the computer.  Use --fps-drop N to simulate a
slower camera (keeps every N-th frame).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402

from detection.mediapipe_detector import MediaPipeFaceEyeDetector  # noqa: E402
from features.blink_detector import BlinkCalibration, BlinkDetector  # noqa: E402
from utils.config import BlinkConfig  # noqa: E402


def perturb(frame, mode: str):
    """Simple image degradations for robustness tests."""
    import numpy as np
    if not mode:
        return frame
    out = frame
    for m in mode.split(","):
        if m == "dark":
            out = cv2.convertScaleAbs(out, alpha=0.35, beta=0)
        elif m == "verydark":
            out = cv2.convertScaleAbs(out, alpha=0.18, beta=0)
        elif m == "bright":
            out = cv2.convertScaleAbs(out, alpha=1.6, beta=40)
        elif m == "noise":
            n = np.random.default_rng(0).normal(0, 18, out.shape)
            out = np.clip(out.astype(np.float32) + n, 0, 255).astype(np.uint8)
        elif m == "blur":
            out = cv2.GaussianBlur(out, (7, 7), 0)
        elif m == "small":
            h, w = out.shape[:2]
            small = cv2.resize(out, (w // 3, h // 3), interpolation=cv2.INTER_AREA)
            out = cv2.copyMakeBorder(small, h // 3, h - h // 3 - small.shape[0], w // 3,
                                     w - w // 3 - small.shape[1], cv2.BORDER_CONSTANT)
        elif m == "lowres":
            h, w = out.shape[:2]
            out = cv2.resize(cv2.resize(out, (320, int(320 * h / w))), (w, h))
        elif m == "rot15":
            h, w = out.shape[:2]
            M = cv2.getRotationMatrix2D((w / 2, h / 2), 15, 1.0)
            out = cv2.warpAffine(out, M, (w, h))
        elif m == "sidelight":
            h, w = out.shape[:2]
            ramp = np.linspace(0.25, 1.15, w, dtype=np.float32)[None, :, None]
            out = np.clip(out.astype(np.float32) * ramp, 0, 255).astype(np.uint8)
        elif m == "jpeg":
            ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 25])
            out = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    return out


def run(video: str, config: BlinkConfig | None = None, calibration: BlinkCalibration | None = None,
        fps_drop: int = 1, perturbation: str = "", mirrored: bool = False,
        dropout: tuple[float, float] | None = None, collect: bool = False) -> dict:
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise SystemExit(f"Cannot open video: {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    det = MediaPipeFaceEyeDetector()
    det.mirrored = mirrored
    blink = BlinkDetector(config or BlinkConfig(), calibration)
    events, frames, i = [], [], 0
    faces = processed = 0
    ms = []
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            t = i / fps
            i += 1
            if (i - 1) % fps_drop:
                continue
            processed += 1
            if dropout and dropout[0] <= t < dropout[1]:
                r = None                          # simulated landmark loss
            else:
                r = det.detect(perturb(frame, perturbation), timestamp_ms=int(t * 1000))
                ms.append(r.processing_ms or 0)
                faces += int(r.face_detected)
            f = blink.update(r, t)
            if collect:
                frames.append({"t": t, "status": f.status, "o": f.openness,
                               "earL": f.left.ear, "earR": f.right.ear,
                               "q": None if r is None else r.quality})
            if f.event is not None:
                e = f.event
                events.append({"kind": e.kind, "start": round(e.start, 3), "end": round(e.end, 3),
                               "duration_ms": round(e.duration * 1000), "closed_ms": round(e.closed_duration * 1000),
                               "min_openness": round(e.min_openness, 3), "eyes": e.eyes, "reason": e.reason})
    finally:
        det.close()
        cap.release()
    ms.sort()
    return {"video": video, "fps": fps, "frames": processed, "face_frames": faces,
            "median_ms": ms[len(ms) // 2] if ms else None, "events": events,
            "complete": blink.complete_blinks, "partial": blink.partial_blinks,
            "long": blink.long_closures, "rejected": blink.rejected_events, "trace": frames}


def score(events: list[dict], truth: list[float], tolerance: float = 0.35,
          kinds=("complete",)) -> dict:
    """Match detected blinks (by time window) to ground-truth blink times."""
    det = [e for e in events if e["kind"] in kinds]
    used = set()
    tp = 0
    missed = []
    for t in truth:
        hit = None
        for k, e in enumerate(det):
            if k in used:
                continue
            if e["start"] - tolerance <= t <= e["end"] + tolerance:
                hit = k
                break
        if hit is None:
            missed.append(t)
        else:
            used.add(hit)
            tp += 1
    false = [det[k]["start"] for k in range(len(det)) if k not in used]
    return {"truth": len(truth), "detected": len(det), "tp": tp, "missed": missed,
            "false_positives": false,
            "recall": round(tp / len(truth), 3) if truth else None,
            "precision": round(tp / len(det), 3) if det else None}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    ap.add_argument("--truth", nargs="*", type=float, help="ground-truth blink times in seconds")
    ap.add_argument("--fps-drop", type=int, default=1)
    ap.add_argument("--perturb", default="", help="dark,verydark,bright,noise,blur,small,lowres,rot15,sidelight,jpeg")
    ap.add_argument("--plot", help="save an EAR/openness plot to this PNG")
    ap.add_argument("--json", help="save the full result as JSON")
    a = ap.parse_args()
    res = run(a.video, fps_drop=a.fps_drop, perturbation=a.perturb, collect=bool(a.plot))
    print(f"{Path(a.video).name}: {res['frames']} frames, face in {res['face_frames']}, "
          f"median {res['median_ms']:.1f} ms/frame")
    for e in res["events"]:
        print(f"  {e['start']:7.2f}s  {e['kind']:<12} {e['duration_ms']:4d} ms "
              f"(closed {e['closed_ms']} ms, min openness {e['min_openness']:.2f}, {e['eyes']}) {e['reason']}")
    print(f"complete={res['complete']} partial={res['partial']} long={res['long']} rejected={res['rejected']}")
    if a.truth:
        print("score:", score(res["events"], a.truth))
    if a.plot:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        tr = res["trace"]
        fig, ax = plt.subplots(figsize=(16, 4))
        ax.plot([f["t"] for f in tr], [f["o"] for f in tr], lw=1, label="openness")
        for e in res["events"]:
            ax.axvspan(e["start"], e["end"], alpha=0.25,
                       color={"complete": "g", "partial": "orange", "long_closure": "purple"}.get(e["kind"], "r"))
        for t in a.truth or []:
            ax.axvline(t, color="k", lw=0.6, ls=":")
        ax.set_ylim(-0.2, 1.4)
        ax.legend()
        fig.tight_layout()
        fig.savefig(a.plot, dpi=80)
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
