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
.venv/bin/python -m pip install --quiet -r requirements.txt
.venv/bin/python -c 'import cv2, numpy, serial, yaml, sys; print(f"Python {sys.version.split()[0]}, OpenCV {cv2.__version__}, NumPy {numpy.__version__}, pySerial {serial.__version__}")'
if command -v ffmpeg >/dev/null 2>&1; then
  echo "FFmpeg found (used to cut test clips as H.264)"
else
  echo "FFmpeg not found: optional, the dataset tool falls back to OpenCV (brew install ffmpeg)"
fi
.venv/bin/python -m pytest -q
echo
echo "Ready. Activate the environment with:  source .venv/bin/activate"
