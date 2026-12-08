#!/usr/bin/env bash
# Build the UI and start Storycut on this machine. CPU defaults.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "ffmpeg is required and was not found on PATH." >&2
  exit 1
fi
if ! command -v node >/dev/null 2>&1; then
  echo "Node.js 20 or newer is required to build the UI." >&2
  exit 1
fi

PY="${PYTHON:-python3}"
if [[ ! -d .venv ]]; then
  "$PY" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r backend/requirements.txt

if ! command -v espeak-ng >/dev/null 2>&1 && ! command -v espeak >/dev/null 2>&1; then
  echo "Note: espeak-ng is not installed. Uploads still work. The spoken sample button needs espeak-ng." >&2
fi

( cd frontend && npm ci && npm run build )

export DATA_DIR="${DATA_DIR:-$ROOT/data}"
export PORT="${PORT:-7860}"
export EPHEMERAL_DISK="${EPHEMERAL_DISK:-0}"
export WHISPER_MODEL="${WHISPER_MODEL:-tiny}"
export WHISPER_DEVICE="${WHISPER_DEVICE:-cpu}"
export WHISPER_COMPUTE_TYPE="${WHISPER_COMPUTE_TYPE:-int8}"
export DEFAULT_RESOLUTION="${DEFAULT_RESOLUTION:-720p}"
export HF_HOME="${HF_HOME:-$DATA_DIR/models}"
export HF_HUB_DISABLE_TELEMETRY=1

echo "Storycut is starting at http://127.0.0.1:${PORT}"
exec python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --app-dir backend
