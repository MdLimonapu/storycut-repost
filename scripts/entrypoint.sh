#!/bin/sh
# Hugging Face runs this container as uid 1000. Keep data on a directory that user can create.
set -eu

target="${DATA_DIR:-/tmp/storycut}"
if ! mkdir -p "$target" 2>/dev/null || [ ! -w "$target" ]; then
  target="${HOME:-/tmp}/storycut"
  mkdir -p "$target"
  export DATA_DIR="$target"
fi

mkdir -p "${MPLCONFIGDIR:-$target/mpl}" "${YOLO_CONFIG_DIR:-$target/ultralytics}"

models="${HF_HOME:-$target/models}"
if ! mkdir -p "$models" 2>/dev/null || [ ! -w "$models" ]; then
  models="$target/models"
  mkdir -p "$models"
  export HF_HOME="$models"
fi

# Optional YouTube cookies (Netscape format) from a Space secret.
if [ -n "${YT_COOKIES_TXT:-}" ]; then
  mkdir -p "$HOME/.config/yt-dlp" /tmp/storycut/yt
  printf '%s\n' "$YT_COOKIES_TXT" > /tmp/storycut/yt/cookies.txt
  printf '%s\n' '--cookies /tmp/storycut/yt/cookies.txt' > "$HOME/.config/yt-dlp/config"
fi

cd /app/backend
exec python -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-7860}"
