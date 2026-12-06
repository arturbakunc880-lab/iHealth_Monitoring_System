# AI model

`face_landmarker.task` — **MediaPipe Face Landmarker** (float16, version 1) by
Google, licensed under the Apache License 2.0
(https://www.apache.org/licenses/LICENSE-2.0). Unmodified.

Official download location:
https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task

SHA-256: `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff`

iHealth checks this checksum every time it starts and falls back to basic
(Haar) detection if the file is missing or different. To (re)install the
official file run `python tools\download_model.py` (needs internet once).

Provenance note: the copy in this folder was obtained from a public GitHub
mirror while preparing S5 (Google's server was not reachable from the build
environment). Its checksum and archive contents match the official release.
For full certainty, run `python tools\download_model.py` once on your PC —
it replaces the file with a fresh copy from Google and verifies it.
