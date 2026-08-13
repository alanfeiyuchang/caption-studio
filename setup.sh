#!/usr/bin/env bash
# One-time setup: virtualenv + Pillow, then a dependency check.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "==> Creating virtualenv in .venv"
python3 -m venv .venv
./.venv/bin/pip install --quiet --upgrade pip
./.venv/bin/pip install --quiet -r requirements.txt

missing=()
command -v ffmpeg  >/dev/null 2>&1 || missing+=("ffmpeg")
command -v ffprobe >/dev/null 2>&1 || missing+=("ffmpeg")
if ! command -v whisper-cli >/dev/null 2>&1; then missing+=("whisper-cpp"); fi

if [ ${#missing[@]} -gt 0 ]; then
  # shellcheck disable=SC2207
  unique=($(printf '%s\n' "${missing[@]}" | sort -u))
  echo
  echo "==> Missing system tools. Install with:"
  echo "    brew install ${unique[*]}"
  echo
fi

echo "==> Done."
./.venv/bin/python -m captionstudio doctor
echo
echo "Next:"
echo "    ./capstudio run /path/to/video.mov"
