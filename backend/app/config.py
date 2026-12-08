"""Runtime configuration. Values are read when asked so tests can change env."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

WHISPER_MODELS = ("off", "tiny", "base", "small")
RESOLUTIONS = ("720p", "1080p", "4k")
CAPTION_STYLES = ("off", "bold", "karaoke", "minimal", "boxed")
LANGUAGES = {"auto": None, "en": "en", "de": "de"}


def data_dir() -> Path:
    raw = os.environ.get("DATA_DIR")
    path = Path(raw) if raw else ROOT / "data"
    path.mkdir(parents=True, exist_ok=True)
    for name in ("uploads", "projects", "jobs", "tmp", "models", "mpl", "ultralytics"):
        (path / name).mkdir(exist_ok=True)
    return path


def frontend_dist() -> Path:
    raw = os.environ.get("FRONTEND_DIST")
    return Path(raw) if raw else ROOT / "frontend" / "dist"


def whisper_model() -> str:
    name = os.environ.get("WHISPER_MODEL", "tiny").strip() or "tiny"
    return name if name in WHISPER_MODELS else "tiny"


def whisper_device() -> str:
    return os.environ.get("WHISPER_DEVICE", "cpu").strip() or "cpu"


def whisper_compute() -> str:
    return os.environ.get("WHISPER_COMPUTE_TYPE", "int8").strip() or "int8"


def app_password() -> str:
    return os.environ.get("APP_PASSWORD", "").strip()


def default_resolution() -> str:
    value = os.environ.get("DEFAULT_RESOLUTION", "720p").strip()
    return value if value in RESOLUTIONS else "720p"


def ephemeral_disk() -> bool:
    return os.environ.get("EPHEMERAL_DISK", "0").strip() in {"1", "true", "yes"}


def yt_max_height() -> int:
    try:
        return max(360, int(os.environ.get("YT_MAX_HEIGHT", "1080")))
    except ValueError:
        return 1080


def port() -> int:
    try:
        return int(os.environ.get("PORT", "7860"))
    except ValueError:
        return 7860
