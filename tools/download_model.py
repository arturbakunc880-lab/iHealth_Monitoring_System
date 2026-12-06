"""
tools/download_model.py
───────────────────────
Downloads Google's MediaPipe Face Landmarker model (face_landmarker.task,
float16 v1, Apache-2.0) into assets/models and verifies its SHA-256.

iHealth ships with this file already; use this script only if it is missing
or the app reports that it is damaged.  Needs internet once.

    .venv\\Scripts\\python tools\\download_model.py
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from detection.mediapipe_detector import MODEL_SHA256, MODEL_URL, default_model_path  # noqa: E402


def main() -> int:
    target = default_model_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".download")
    print(f"Downloading {MODEL_URL}")
    try:
        urllib.request.urlretrieve(MODEL_URL, tmp)
    except OSError as exc:
        print(f"Download failed: {exc}")
        return 1
    digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
    if digest != MODEL_SHA256:
        tmp.unlink(missing_ok=True)
        print(f"Checksum mismatch ({digest}); file not installed.")
        return 1
    tmp.replace(target)
    print(f"Model installed: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
