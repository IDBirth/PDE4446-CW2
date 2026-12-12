#!/usr/bin/env bash
# Create the project's Python environment in .venv and check that it works.
#
#   ./scripts/setup_env.sh                      # finds Python 3.10+ on the PATH
#   PYTHON=/path/to/python3 ./scripts/setup_env.sh
#
# Safe to run again: it reuses an existing .venv and only installs what is
# missing or out of date. macOS and Linux; on Windows run the commands in the
# README's Setup section instead.
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-}"
if [ -z "$PYTHON" ]; then
  for candidate in python3.11 python3.12 python3.10 python3; do
    if command -v "$candidate" >/dev/null 2>&1 &&
       "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
      PYTHON="$candidate"
      break
    fi
  done
fi
if [ -z "$PYTHON" ]; then
  echo "error: Python 3.10 or newer not found. Install it from python.org." >&2
  exit 1
fi

if [ -d .venv ] && ! .venv/bin/python -c 'import sys' >/dev/null 2>&1; then
  echo "error: .venv exists but does not work (was Python moved?). Delete it and run again." >&2
  exit 1
fi
if [ ! -d .venv ]; then
  echo "Creating .venv with $("$PYTHON" --version) ($PYTHON)"
  "$PYTHON" -m venv .venv
fi

.venv/bin/python -m pip install --quiet --upgrade pip
# opencv-contrib-python (for the CSRT tracker) replaces opencv-python, which
# environments made before 12 Dec 2026 have. Both write the same cv2 folder,
# so remove the old one and reinstall the new one whole.
if .venv/bin/python -m pip show opencv-python >/dev/null 2>&1; then
  echo "Replacing opencv-python with opencv-contrib-python (for the CSRT tracker)"
  .venv/bin/python -m pip uninstall --quiet -y opencv-python
  .venv/bin/python -m pip install --quiet --force-reinstall --no-deps \
    "$(grep '^opencv-contrib-python' requirements.txt)"
fi
.venv/bin/python -m pip install --quiet -r requirements.txt
.venv/bin/python -c 'import cv2, numpy, serial, yaml, sys; csrt = "yes" if hasattr(cv2, "TrackerCSRT_create") else "MISSING"; print(f"Python {sys.version.split()[0]}, OpenCV {cv2.__version__} (CSRT {csrt}), NumPy {numpy.__version__}, pySerial {serial.__version__}")'
if command -v ffmpeg >/dev/null 2>&1; then
  echo "FFmpeg found (used to cut test clips as H.264)"
else
  echo "FFmpeg not found: optional, the dataset tool falls back to OpenCV (brew install ffmpeg)"
fi
.venv/bin/python -m pytest -q
echo
echo "Ready. Activate the environment with:  source .venv/bin/activate"
