"""Display titles and download filenames that are safe on macOS and Windows."""

from __future__ import annotations

import re
from pathlib import Path

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{n}" for n in range(1, 10)),
    *(f"LPT{n}" for n in range(1, 10)),
}


def clean_title(value: str | None, limit: int = 100) -> str:
    text = _INVALID.sub(" ", value or "")
    text = re.sub(r"\s+", " ", text).strip(" .")
    if not text:
        return ""
    text = text[:limit].rstrip(" .")
    if text.upper() in _RESERVED:
        text = f"{text} video"
    return text


def source_title(filename: str | None, youtube_title: str | None = None) -> str:
    if youtube_title and clean_title(youtube_title):
        return clean_title(youtube_title)
    stem = Path(filename or "").stem
    return clean_title(stem) or "Untitled"


def download_name(title: str | None, kind: str, index: int | None = None) -> str:
    base = clean_title(title) or "storycut"
    number = 1 if index is None else index
    return f"{base} - short {number}.mp4"
